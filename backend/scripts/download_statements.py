"""Download every bank statement that survey_aggregator points to, from S3 to data/s3_statements.

    uv run python -m scripts.download_statements

It asks for the database password (or reads STATEMENT_DB_PASSWORD). The AWS key comes from the
"finvesco" profile. The database and S3 are only read. The run can be stopped and started again:
files already here are kept, and failed ones are tried again.

It writes, all inside data/ (which git ignores):
  s3_statements/<file id>.<extension>   the files, without the customer's name or the password
  s3_statements/manifest.csv            file ID, S3 path, SHA-256, size and status of each file
  s3_statements/responses/<file id>.json  Orchestrator's stored answer, where the database has one
  s3_passwords.json                     the PDF passwords, readable only by this user

It prints counts only.
"""

import argparse
import csv
import getpass
import hashlib
import json
import os
import re
import sys
import time
from collections import Counter
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

import boto3
import requests
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from bs4 import BeautifulSoup

from app.settings import Settings

SITE = "https://db.srikaracooperative.com/phpmyadmin/index.php"
BUCKET = "assessement-prod"  # spelled this way in AWS
# Where a row keeps its statement uploads: the first one, further ones, and those given when the
# bank's own link was refused
UPLOAD_KEYS = {
    "statement": "sixMonthsStatementUpload",
    "additional": "additionalSixMonthsStatements",
    "refused": "multiplestatments",
}
PAGE = 200
THREADS = 8
ATTEMPTS = 4
SAVE_EVERY = 50
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")

DOWNLOADED, DUPLICATE, PENDING = "DOWNLOADED", "DUPLICATE", "PENDING"

Json = dict[str, Any]


@dataclass
class Entry:
    """One file in S3. Several database rows can point to the same file."""

    file_id: str
    s3_path: str
    extension: str
    source: str = ""
    db_rows: str = ""
    survey_ids: str = ""
    declared_size: int = 0
    size: int = 0
    sha256: str = ""
    status: str = PENDING
    duplicate_of: str = ""
    has_password: bool = False
    has_response: bool = False
    attempts: int = 0


@dataclass
class Listing:
    entries: dict[str, Entry] = field(default_factory=dict)  # by S3 path
    passwords: dict[str, str] = field(default_factory=dict)  # by file ID
    responses: dict[str, Any] = field(default_factory=dict)  # by file ID
    rows: int = 0
    uploads: int = 0
    without_path: int = 0


# ---------------------------------------------------------------- the database


class Database:
    """Reads through phpMyAdmin, whose certificate can be verified, unlike that of port 3306."""

    def __init__(self, user: str, password: str) -> None:
        self.user, self.password = user, password
        self.web = requests.Session()
        self.token = ""
        self._log_in()

    def _log_in(self) -> None:
        form = _login_form(self.web.get(SITE, params={"route": "/"}, timeout=60).text)
        form |= {"pma_username": self.user, "pma_password": self.password, "server": "1"}
        page = self.web.post(SITE, params={"route": "/"}, data=form, timeout=60).text
        if _login_form(page):
            sys.exit("The database did not accept the user name or password.")
        token = BeautifulSoup(page, "html.parser").find("input", {"name": "token"})
        self.token = str(token["value"]) if token else ""

    def select(self, sql: str) -> list[list[str]]:
        """The rows of a SELECT. Tries again, with a new login, when the site fails."""
        if not sql.startswith("SELECT "):
            raise ValueError("Only SELECT is allowed")
        for attempt in range(ATTEMPTS):
            try:
                return self._select(sql)
            except (requests.RequestException, ValueError):
                if attempt == ATTEMPTS - 1:
                    raise
                time.sleep(2**attempt)
                self._log_in()
        return []

    def _select(self, sql: str) -> list[list[str]]:
        data = {"db": "bla", "table": "survey_aggregator", "sql_query": sql, "token": self.token}
        data |= {"ajax_request": "true", "pftext": "F", "session_max_rows": str(PAGE)}
        reply = self.web.post(SITE, params={"route": "/sql"}, data=data, timeout=180).json()
        if not reply.get("success"):
            raise ValueError("The database refused the query")
        page = BeautifulSoup(str(reply.get("message", "")), "html.parser")
        rows = page.select("table.table_results tbody tr")
        cells = [[cell.get_text() for cell in row.select("td.data")] for row in rows]
        return [row for row in cells if row]  # the table repeats its headings between rows


def _login_form(page: str) -> dict[str, str]:
    form = BeautifulSoup(page, "html.parser").find("form", id="login_form")
    inputs = form.find_all("input") if form else []
    return {str(item["name"]): str(item.get("value", "")) for item in inputs if item.get("name")}


def upload_rows(database: Database) -> Iterator[tuple[int, str, dict[str, Any]]]:
    """Row number, survey number and the statement uploads by source, oldest row first."""
    keys = list(UPLOAD_KEYS.values())
    found = ", ".join(f"JSON_EXTRACT(aggregator_data, '$**.{key}')" for key in keys)
    wanted = " OR ".join(f"aggregator_data LIKE '%{key}%'" for key in keys)
    after = 0
    while True:
        rows = database.select(
            f"SELECT id, survey_id, JSON_ARRAY({found}) FROM survey_aggregator "
            f"WHERE id > {after} AND ({wanted}) ORDER BY id LIMIT {PAGE}"
        )
        if not rows:
            return
        for number, survey, uploads in rows:
            after = int(number)
            yield after, survey, dict(zip(UPLOAD_KEYS, json.loads(uploads), strict=True))


def other_pdf_fields(database: Database) -> Counter[str]:
    """Names of other fields that hold a PDF path, so that no kind of file is overlooked."""
    found: Counter[str] = Counter()
    after = 0
    while True:
        rows = database.select(
            "SELECT id, JSON_SEARCH(aggregator_data, 'all', '%.pdf') FROM survey_aggregator "
            f"WHERE id > {after} AND aggregator_data LIKE '%.pdf%' ORDER BY id LIMIT {PAGE}"
        )
        if not rows:
            return found
        for number, paths in rows:
            after = int(number)
            listed = json.loads(paths) if paths not in ("", "NULL") else []
            for path in [listed] if isinstance(listed, str) else listed:
                name = re.sub(r"\[\d+\]", "[]", path)
                if not any(key in name for key in UPLOAD_KEYS.values()):
                    found[name] += 1


# ---------------------------------------------------------------- the list of files


def uploads_in(value: Any) -> Iterator[Json]:
    """Every upload record in what the database returned, however it is nested."""
    if isinstance(value, dict):
        if "uploadedPath" in value:
            yield value
        else:
            for item in value.values():
                yield from uploads_in(item)
    elif isinstance(value, list):
        for item in value:
            yield from uploads_in(item)


def file_id_of(s3_path: str, taken: set[str]) -> str:
    """The upload's own random ID where its name starts with one, else a hash of the path."""
    match = UUID.match(s3_path.rsplit("/", 1)[-1].lower())
    if match and match[0] not in taken:
        return match[0]
    return "p" + hashlib.sha256(s3_path.encode()).hexdigest()[:24]


def extension_of(s3_path: str) -> str:
    name = s3_path.rsplit("/", 1)[-1]
    ending = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    return ending if re.fullmatch(r"[a-z0-9]{1,5}", ending) else "bin"


def add_row(listing: Listing, number: int, survey: str, groups: dict[str, Any]) -> None:
    listing.rows += 1
    for source, uploads in groups.items():
        for upload in uploads_in(uploads):
            _add_upload(listing, number, survey, source, upload)


def _add_upload(listing: Listing, number: int, survey: str, source: str, upload: Json) -> None:
    listing.uploads += 1
    s3_path = str(upload.get("uploadedPath") or "").strip().lstrip("/")
    if not s3_path:
        listing.without_path += 1
        return
    entry = listing.entries.get(s3_path)
    if entry is None:
        taken = {item.file_id for item in listing.entries.values()}
        entry = Entry(file_id_of(s3_path, taken), s3_path, extension_of(s3_path), source)
        listing.entries[s3_path] = entry
    entry.db_rows = _joined(entry.db_rows, str(number))
    entry.survey_ids = _joined(entry.survey_ids, str(survey))
    size = upload.get("size")
    entry.declared_size = size if isinstance(size, int) else entry.declared_size
    if upload.get("password"):  # the newest row wins
        listing.passwords[entry.file_id] = str(upload["password"])
        entry.has_password = True
    if upload.get("pdfAnalyticsResponse"):
        listing.responses[entry.file_id] = upload["pdfAnalyticsResponse"]
        entry.has_response = True


def _joined(text: str, value: str) -> str:
    values = text.split(";") if text else []
    return ";".join(values if value in values else [*values, value])


# ---------------------------------------------------------------- files on disk


def read_manifest(path: Path) -> dict[str, Entry]:
    """Earlier results by S3 path."""
    if not path.exists():
        return {}
    numbers = {"declared_size", "size", "attempts"}
    flags = {"has_password", "has_response"}
    result = {}
    with path.open(newline="") as handle:
        for row in csv.DictReader(handle):
            values: Json = {
                name: int(text or 0)
                if name in numbers
                else text == "True"
                if name in flags
                else text
                for name, text in row.items()
            }
            result[values["s3_path"]] = Entry(**values)
    return result


def write_manifest(path: Path, entries: list[Entry]) -> None:
    temporary = path.with_suffix(".tmp")
    with temporary.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=[item.name for item in fields(Entry)])
        writer.writeheader()
        writer.writerows(asdict(entry) for entry in sorted(entries, key=lambda e: e.file_id))
    temporary.replace(path)


def write_private(path: Path, value: Any) -> None:
    """Readable and writable by this user only."""
    temporary = path.with_suffix(".tmp")
    handle = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(handle, "w") as stream:
        json.dump(value, stream, ensure_ascii=False, sort_keys=True)
    temporary.chmod(0o600)
    temporary.replace(path)


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def adopt_earlier_files(folder: Path, entries: list[Entry]) -> int:
    """Files of the first downloader had the survey number and the password in their names."""
    moved = 0
    for entry in entries:
        start = entry.s3_path.rsplit("/", 1)[-1][:8]
        target = folder / f"{entry.file_id}.{entry.extension}"
        for survey in entry.survey_ids.split(";"):
            for old in folder.glob(f"survey{survey}_{start}*.pdf"):
                if target.exists():
                    old.unlink()
                else:
                    old.rename(target)
                moved += 1
    return moved


def keep_earlier_results(entries: list[Entry], earlier: dict[str, Entry], folder: Path) -> None:
    """A file that is here in full, with its hash known, is not downloaded again."""
    for entry in entries:
        old = earlier.get(entry.s3_path)
        target = folder / f"{entry.file_id}.{entry.extension}"
        if old is None or old.file_id != entry.file_id:
            continue
        entry.attempts = old.attempts
        here = target.exists() and target.stat().st_size == old.size and bool(old.sha256)
        if old.status in (DOWNLOADED, DUPLICATE) and here:
            entry.size, entry.sha256, entry.status = old.size, old.sha256, DOWNLOADED


def download(s3: Any, entry: Entry, folder: Path) -> None:
    """Sets the entry's status: DOWNLOADED or the reason it failed."""
    target = folder / f"{entry.file_id}.{entry.extension}"
    partial = target.with_suffix(target.suffix + ".part")
    # The database shows some spaces of a name as no-break spaces; S3 has the plain space.
    for key in dict.fromkeys([entry.s3_path, entry.s3_path.replace("\u00a0", " ")]):
        if _fetch(s3, key, entry, partial):
            partial.replace(target)
            entry.size, entry.sha256 = target.stat().st_size, sha256_of(target)
            entry.status = "EMPTY_FILE" if entry.size == 0 else DOWNLOADED
            return
    partial.unlink(missing_ok=True)


def _fetch(s3: Any, key: str, entry: Entry, partial: Path) -> bool:
    for attempt in range(ATTEMPTS):
        entry.attempts += 1
        try:
            s3.download_file(BUCKET, key, str(partial))
        except ClientError as error:
            code = str(error.response.get("Error", {}).get("Code", "Unknown"))
            reason = {"404": "NOT_IN_S3", "NoSuchKey": "NOT_IN_S3", "403": "ACCESS_DENIED"}
            entry.status = reason.get(code, f"S3_{code}")
            if code in ("404", "NoSuchKey", "403", "AccessDenied"):
                return False  # trying again would not help
        except (BotoCoreError, OSError) as error:
            entry.status = f"FAILED_{type(error).__name__}"
        else:
            return True
        time.sleep(2**attempt)
    return False


def mark_duplicates(entries: list[Entry]) -> None:
    """Of files with the same content, the one of the oldest row is kept as the original."""
    first: dict[str, str] = {}
    for entry in sorted(entries, key=lambda e: (int(e.db_rows.split(";")[0] or 0), e.file_id)):
        if entry.status not in (DOWNLOADED, DUPLICATE):
            continue
        original = first.setdefault(entry.sha256, entry.file_id)
        same = original == entry.file_id
        entry.status, entry.duplicate_of = (DOWNLOADED, "") if same else (DUPLICATE, original)


# ---------------------------------------------------------------- the run


def summary(listing: Listing, entries: list[Entry]) -> str:
    statuses = Counter(entry.status for entry in entries)
    failed = {
        name: count for name, count in statuses.items() if name not in (DOWNLOADED, DUPLICATE)
    }
    lines = [
        f"database rows with a statement field   {listing.rows}",
        f"statement uploads in those rows        {listing.uploads}",
        f"  without a file path (nothing in S3)  {listing.without_path}",
        f"different files found                  {len(entries)}",
        f"  downloaded                           {statuses[DOWNLOADED] + statuses[DUPLICATE]}",
        f"    of which copies of another file    {statuses[DUPLICATE]}",
        f"  failed                               {sum(failed.values())} {failed or ''}",
        f"  by type                              {dict(Counter(e.extension for e in entries))}",
        f"  by source                            {dict(Counter(e.source for e in entries))}",
        f"with a password                        {sum(e.has_password for e in entries)}",
        f"with a stored Orchestrator answer      {sum(e.has_response for e in entries)}",
    ]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Download every bank statement from S3")
    parser.add_argument("--user", default="ishaan", help="database user")
    parser.add_argument("--limit", type=int, default=0, help="only this many files (for a trial)")
    options = parser.parse_args()
    password = os.environ.get("STATEMENT_DB_PASSWORD") or getpass.getpass("Database password: ")

    data = Settings().data_dir
    folder = data / "s3_statements"
    (folder / "responses").mkdir(parents=True, exist_ok=True)
    folder.chmod(0o700)
    (folder / "responses").chmod(0o700)
    manifest = folder / "manifest.csv"

    database = Database(options.user, password)
    listing = Listing()
    for number, survey, uploads in upload_rows(database):
        add_row(listing, number, survey, uploads)
        if listing.rows % 2000 == 0:
            print(f"read {listing.rows} database rows", flush=True)
    entries = list(listing.entries.values())
    write_private(data / "s3_passwords.json", listing.passwords)
    for file_id, response in listing.responses.items():
        write_private(folder / "responses" / f"{file_id}.json", response)
    adopted = adopt_earlier_files(folder, entries)
    keep_earlier_results(entries, read_manifest(manifest), folder)
    write_manifest(manifest, entries)
    print(f"{len(entries)} files listed, {adopted} earlier files renamed", flush=True)

    todo = [entry for entry in entries if entry.status != DOWNLOADED]
    todo = todo[: options.limit] if options.limit else todo
    session = boto3.Session(profile_name="finvesco", region_name="ap-south-1")
    retries = Config(retries={"max_attempts": 5, "mode": "adaptive"}, max_pool_connections=THREADS)
    s3 = session.client("s3", config=retries)
    try:
        with ThreadPoolExecutor(THREADS) as pool:
            jobs = [pool.submit(download, s3, entry, folder) for entry in todo]
            for done, job in enumerate(as_completed(jobs), start=1):
                job.result()
                if done % SAVE_EVERY == 0:
                    write_manifest(manifest, entries)
                    print(f"{done} of {len(todo)} files tried", flush=True)
    finally:
        mark_duplicates(entries)
        write_manifest(manifest, entries)

    print(summary(listing, entries))
    try:
        others = other_pdf_fields(database)
        print("PDF paths in other fields:", dict(others) or "none")
    except (requests.RequestException, ValueError):
        print("PDF paths in other fields: could not be checked")
    if any(entry.status not in (DOWNLOADED, DUPLICATE) for entry in entries):
        print("Run the same command again to retry the files that failed.")


if __name__ == "__main__":
    main()
