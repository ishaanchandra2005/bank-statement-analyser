# /// script
# requires-python = ">=3.11"
# dependencies = ["boto3", "requests", "beautifulsoup4"]
# ///
# mypy: ignore-errors
"""Download the newest bank statement PDFs from S3, using the paths in survey_aggregator.

    uv run scripts/download_statements.py --limit 10

It asks for the database password (or reads STATEMENT_DB_PASSWORD). The AWS key comes from the
"finvesco" profile. Files go to data/s3_statements, which git ignores. A PDF's password is put at
the end of its name, where StatementLens looks for it. Nothing is changed in the database or S3.
"""

import argparse
import getpass
import json
import os
import re
import sys
from collections import Counter
from pathlib import Path

import boto3
import requests
from botocore.exceptions import ClientError
from bs4 import BeautifulSoup

SITE = "https://db.srikaracooperative.com/phpmyadmin/index.php"
BUCKET = "assessement-prod"  # spelled this way in AWS
FOLDER = Path(__file__).resolve().parents[1] / "data" / "s3_statements"
PAGE = 25


class Database:
    """Reads through phpMyAdmin, whose certificate can be verified, unlike that of port 3306."""

    def __init__(self, user: str, password: str) -> None:
        self.web = requests.Session()
        form = self._login_form(self.web.get(SITE, params={"route": "/"}, timeout=30).text)
        form |= {"pma_username": user, "pma_password": password, "server": "1"}
        page = self.web.post(SITE, params={"route": "/"}, data=form, timeout=30).text
        if self._login_form(page):
            sys.exit("The database did not accept the user name or password.")
        token = BeautifulSoup(page, "html.parser").find("input", {"name": "token"})
        self.token = token["value"]

    @staticmethod
    def _login_form(page: str) -> dict[str, str]:
        form = BeautifulSoup(page, "html.parser").find("form", id="login_form")
        fields = form.find_all("input") if form else []
        return {field["name"]: field.get("value", "") for field in fields if field.get("name")}

    def select(self, sql: str) -> list[list[str]]:
        data = {"db": "bla", "table": "survey_aggregator", "sql_query": sql, "token": self.token}
        data |= {"ajax_request": "true", "pftext": "F", "session_max_rows": PAGE}
        reply = self.web.post(SITE, params={"route": "/sql"}, data=data, timeout=90).json()
        if not reply.get("success"):
            sys.exit("The database refused the query.")
        page = BeautifulSoup(str(reply.get("message", "")), "html.parser")
        rows = page.select("table.table_results tbody tr")
        return [[cell.get_text() for cell in row.select("td.data")] for row in rows]


def statements(database: Database):
    """Survey number, path and password of each statement PDF, newest first."""
    before = 2**31 - 1
    while True:
        rows = database.select(
            "SELECT id, survey_id, aggregator_data FROM survey_aggregator "
            f"WHERE id < {before} AND aggregator_data LIKE '%.pdf%' ORDER BY id DESC LIMIT {PAGE}"
        )
        if not rows:
            return
        for number, survey, text in rows:
            before = int(number)
            scanners = json.loads(text).get("multiple_scanners") or {}
            for bank in scanners.get("bankScannerDetails") or []:
                upload = bank.get("sixMonthsStatementUpload") or {}
                path = upload.get("uploadedPath") or ""
                if path.lower().endswith(".pdf"):
                    yield survey, path, upload.get("password") or ""


def file_name(survey: str, path: str, password: str) -> str:
    """Without the customer's name, which the original file name may hold."""
    name = f"survey{survey}_{path.rsplit('/', 1)[-1][:8]}"
    usable = password and not re.search(r"[/\\\x00]", password)
    return f"{name}_password_{password}.pdf" if usable else f"{name}.pdf"


def main() -> None:
    parser = argparse.ArgumentParser(description="Download bank statement PDFs from S3")
    parser.add_argument("--limit", type=int, default=10, help="how many PDFs (default 10)")
    parser.add_argument("--user", default="ishaan", help="database user")
    options = parser.parse_args()
    password = os.environ.get("STATEMENT_DB_PASSWORD") or getpass.getpass("Database password: ")

    database = Database(options.user, password)
    s3 = boto3.Session(profile_name="finvesco", region_name="ap-south-1").client("s3")
    FOLDER.mkdir(parents=True, exist_ok=True)
    FOLDER.chmod(0o700)
    results: Counter[str] = Counter()
    for count, (survey, path, secret) in enumerate(statements(database), start=1):
        target = FOLDER / file_name(survey, path, secret)
        if target.exists():
            results["already here"] += 1
        else:
            try:
                s3.download_file(BUCKET, path, str(target))
                results["downloaded"] += 1
            except ClientError as error:
                results[f"failed: {error.response['Error']['Code']}"] += 1
        if count >= options.limit:
            break
    print(dict(results), "in", FOLDER)


if __name__ == "__main__":
    main()
