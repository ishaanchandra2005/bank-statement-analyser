"""The S3 downloader, with made-up paths and a stand-in for S3."""

import json
from pathlib import Path
from typing import Any

from botocore.exceptions import ClientError

from scripts import download_statements as dl

FIRST = "surveys/2026/01/02/11111111-2222-3333-4444-555555555555_made up name.pdf"
SECOND = "surveys/2026/01/03/66666666-2222-3333-4444-555555555555_other.PDF"
MISSING = "surveys/2026/01/04/no-id-in-this-name.jpg"


class FakeS3:
    def __init__(self, files: dict[str, bytes], failures: int = 0) -> None:
        self.files, self.failures, self.calls = files, failures, 0

    def download_file(self, bucket: str, key: str, target: str) -> None:
        self.calls += 1
        assert bucket == dl.BUCKET
        if self.failures:
            self.failures -= 1
            raise ClientError({"Error": {"Code": "SlowDown"}}, "GetObject")
        if key not in self.files:
            raise ClientError({"Error": {"Code": "404"}}, "GetObject")
        Path(target).write_bytes(self.files[key])


def _upload(path: str, **more: Any) -> dict[str, Any]:
    return {"name": "x", "uploadedPath": path, "size": 3, "password": "", **more}


def _listing() -> dl.Listing:
    listing = dl.Listing()
    dl.add_row(listing, 1, "70", {"statement": [_upload(FIRST, password="pw"), _upload("")]})
    dl.add_row(
        listing, 2, "70", {"statement": [[_upload(FIRST)]], "additional": {"x": _upload(SECOND)}}
    )
    dl.add_row(
        listing,
        3,
        "71",
        {"refused": [_upload(MISSING, pdfAnalyticsResponse={"a": 1})], "additional": None},
    )
    return listing


def test_rows_become_one_entry_per_file() -> None:
    listing = _listing()
    first, second, missing = (listing.entries[path] for path in (FIRST, SECOND, MISSING))
    assert (listing.rows, listing.uploads, listing.without_path) == (3, 5, 1)
    assert (first.file_id, first.db_rows, first.survey_ids) == (FIRST[19:55], "1;2", "70")
    assert (second.extension, missing.extension) == ("pdf", "jpg")
    assert missing.file_id.startswith("p") and len(missing.file_id) == 25
    assert (first.source, second.source, missing.source) == ("statement", "additional", "refused")
    assert listing.passwords == {first.file_id: "pw"}
    assert first.has_password and missing.has_response and not second.has_response


def test_names_on_disk_hold_no_customer_name_or_password(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setattr(dl.time, "sleep", lambda _seconds: None)
    listing = _listing()
    entries = list(listing.entries.values())
    s3 = FakeS3({FIRST: b"%PDF same", SECOND: b"%PDF same"}, failures=1)
    for entry in entries:
        dl.download(s3, entry, tmp_path)
    dl.mark_duplicates(entries)
    first, second, missing = entries
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        f"{first.file_id}.pdf",
        f"{second.file_id}.pdf",
    ]
    assert (first.status, first.attempts, first.size) == (dl.DOWNLOADED, 2, 9)
    assert (second.status, second.duplicate_of) == (dl.DUPLICATE, first.file_id)
    assert (missing.status, missing.attempts) == ("NOT_IN_S3", 1)


def test_a_second_run_downloads_only_what_is_missing(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setattr(dl.time, "sleep", lambda _seconds: None)
    entries = list(_listing().entries.values())
    s3 = FakeS3({FIRST: b"%PDF one", SECOND: b"%PDF two"})
    for entry in entries:
        dl.download(s3, entry, tmp_path)
    dl.write_manifest(tmp_path / "manifest.csv", entries)
    (tmp_path / f"{entries[1].file_id}.pdf").write_bytes(b"cut")  # a damaged file

    again = list(_listing().entries.values())
    dl.keep_earlier_results(again, dl.read_manifest(tmp_path / "manifest.csv"), tmp_path)
    assert [entry.status for entry in again] == [dl.DOWNLOADED, dl.PENDING, dl.PENDING]
    assert again[0].sha256 == entries[0].sha256
    assert again[2].attempts == 1


def test_earlier_file_names_are_replaced(tmp_path: Path) -> None:
    entries = list(_listing().entries.values())
    (tmp_path / "survey70_11111111_password_pw.pdf").write_bytes(b"%PDF")
    assert dl.adopt_earlier_files(tmp_path, entries) == 1
    assert [p.name for p in tmp_path.iterdir()] == [f"{entries[0].file_id}.pdf"]


def test_the_password_file_is_private(tmp_path: Path) -> None:
    path = tmp_path / "passwords.json"
    dl.write_private(path, {"id": "pw"})
    assert path.stat().st_mode & 0o777 == 0o600
    assert json.loads(path.read_text()) == {"id": "pw"}


def test_a_no_break_space_in_the_path_is_tried_as_a_plain_space(tmp_path: Path) -> None:
    listing = dl.Listing()
    shown = "surveys/2026/01/02/77777777-2222-3333-4444-555555555555_a\u00a0b.pdf"
    dl.add_row(listing, 1, "70", {"statement": [_upload(shown)]})
    (entry,) = listing.entries.values()
    dl.download(FakeS3({shown.replace("\u00a0", " "): b"%PDF"}), entry, tmp_path)
    assert (entry.status, entry.attempts) == (dl.DOWNLOADED, 2)
