import json
from datetime import datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.enums import JobStatus, RequestStatus, SubStatus
from app.models import AnalysisRequest, Job
from app.pipeline import runner
from app.settings import Settings
from tests.pdfs import make_pdf

URL = "/api/requests"


def _post(
    client: TestClient,
    *pdfs: bytes,
    tracking_id: str = "LOAN-1",
    config: dict[str, Any] | None = None,
    names: list[str] | None = None,
) -> Any:
    names = names or [f"file{n}.pdf" for n in range(len(pdfs))]
    files = [
        ("files", (name, pdf, "application/pdf")) for name, pdf in zip(names, pdfs, strict=True)
    ]
    data = {"trackingId": tracking_id, "config": json.dumps(config or {})}
    return client.post(URL, data=data, files=files)


def _submit(client: TestClient, *pdfs: bytes, **kwargs: Any) -> dict[str, Any]:
    """Submit, then re-read the request: the test client finishes the job before returning."""
    response = _post(client, *pdfs, **kwargs)
    assert response.status_code == 201, response.text
    body: dict[str, Any] = client.get(f"{URL}/{response.json()['runId']}").json()
    return body


def _messages(response: Any) -> str:
    assert response.status_code == 422, response.text
    return " ".join(error["message"] for error in response.json()["errors"])


def test_digital_pdf_completes(client: TestClient) -> None:
    body = _submit(client, make_pdf("tt"), make_pdf("t", tag="B"))
    assert (body["status"], body["subStatus"]) == ("COMPLETED", None)
    assert (body["pageCount"], body["fileCount"]) == (3, 2)
    assert [file["responseStatus"] for file in body["files"]] == ["PASSED", "PASSED"]


def test_new_request_starts_queued(client: TestClient) -> None:
    assert _post(client, make_pdf()).json()["status"] == "QUEUED"


@pytest.mark.parametrize(
    ("pdf", "reason"),
    [
        (make_pdf("ss"), "SCANNED_PDF"),
        (make_pdf("t", password="secret"), "PASSWORD_PROTECTED"),
        (make_pdf("b"), "EMPTY_PDF"),
        (b"%PDF-1.4 this is not really a pdf", "UNREADABLE_PDF"),
    ],
)
def test_unreadable_files_fail_validation(client: TestClient, pdf: bytes, reason: str) -> None:
    body = _submit(client, make_pdf(), pdf)
    assert (body["status"], body["subStatus"]) == ("ERRORED", "VALIDATION_FAILED")
    errors = client.get(f"{URL}/{body['runId']}/errors").json()
    good, bad = errors["files"]
    assert (good["responseStatus"], good["errorReason"]) == ("PASSED", None)
    assert (bad["responseStatus"], bad["errorReason"]) == ("FAILED", reason)
    assert bad["errorSummary"] and bad["missingFields"] is None


def test_scan_policy_all_skips_the_scan(client: TestClient) -> None:
    body = _submit(client, make_pdf(), make_pdf("s"), config={"scanPolicy": "REJECT_IF_ALL"})
    assert body["status"] == "COMPLETED"
    assert [file["responseStatus"] for file in body["files"]] == ["PASSED", "SKIPPED"]


def test_scan_policy_all_rejects_when_every_file_is_scanned(client: TestClient) -> None:
    body = _submit(client, make_pdf("s"), make_pdf("ss"), config={"scanPolicy": "REJECT_IF_ALL"})
    assert (body["status"], body["subStatus"]) == ("ERRORED", "VALIDATION_FAILED")


def test_a_scanned_page_in_a_digital_file_is_a_warning(client: TestClient) -> None:
    body = _submit(client, make_pdf("tst"))
    assert body["status"] == "COMPLETED"
    assert "page 2" in body["files"][0]["warnings"][0]


def test_upload_rejections(client: TestClient, settings: Settings) -> None:
    pdf = make_pdf()
    assert "Tracking ID" in _messages(_post(client, pdf, tracking_id="  "))
    assert "at least one" in _messages(client.post(URL, data={"trackingId": "X"}))
    many = [make_pdf(tag=str(n)) for n in range(13)]
    assert "at most 12" in _messages(_post(client, *many))
    assert "not a PDF" in _messages(_post(client, b"hello", names=["a.pdf"]))
    assert "not a PDF" in _messages(_post(client, pdf, names=["a.txt"]))
    assert "exact copy" in _messages(_post(client, pdf, pdf))
    settings.max_total_bytes = 10
    assert "add up to more" in _messages(_post(client, pdf))
    assert client.get(URL).json()["total"] == 0


def test_config_errors_do_not_echo_the_rejected_value(client: TestClient) -> None:
    config = {"odCcLimits": [{"accountNumber": "99998888!!", "limit": 5}]}
    response = _post(client, make_pdf(), config=config)
    assert response.status_code == 422 and "99998888" not in response.text


def test_config_is_masked_in_responses(client: TestClient) -> None:
    config = {
        "odCcLimits": [{"accountNumber": "123456789012", "limit": 50000}],
        "relatedEntities": [{"name": "Test Person", "mobile": "9000000001", "accountNumber": ""}],
    }
    body = _submit(client, make_pdf(), config=config)
    assert body["config"]["odCcLimits"][0]["accountNumber"] == "XXXXXXXX9012"
    assert body["config"]["relatedEntities"][0]["mobile"] == "XXXXXX0001"


def test_list_filters_and_order(client: TestClient, settings: Settings) -> None:
    _submit(client, make_pdf(), tracking_id="LOAN-100")
    _submit(client, make_pdf("s"), tracking_id="CARD_200")

    def ids(**params: Any) -> list[str]:
        return [row["trackingId"] for row in client.get(URL, params=params).json()["items"]]

    assert ids() == ["CARD_200", "LOAN-100"]
    assert ids(trackingId="an-1") == ["LOAN-100"]
    assert ids(trackingId="_") == ["CARD_200"]  # a literal underscore, not a wildcard
    assert ids(status="ERRORED") == ["CARD_200"]
    assert ids(createdBy=settings.super_admin_email[:5]) == ["CARD_200", "LOAN-100"]
    assert ids(createdBy="nobody-here") == []
    today = datetime.now(settings.tz).date()
    assert len(ids(dateFrom=today, dateTo=today)) == 2
    assert ids(dateTo=today - timedelta(days=1)) == []


def test_list_rejects_bad_input(client: TestClient, settings: Settings) -> None:
    tomorrow = datetime.now(settings.tz).date() + timedelta(days=1)
    assert "future" in _messages(client.get(URL, params={"dateTo": tomorrow}))
    params = {"dateFrom": "2026-02-02", "dateTo": "2026-02-01"}
    assert "after the end date" in _messages(client.get(URL, params=params))
    assert client.get(URL, params={"pageSize": 7}).status_code == 422


def test_pagination(client: TestClient) -> None:
    for number in range(6):
        _submit(client, make_pdf(), tracking_id=f"T{number}")
    body = client.get(URL, params={"pageSize": 5, "page": 2}).json()
    assert (body["total"], body["pageCount"]) == (6, 2)
    assert [row["trackingId"] for row in body["items"]] == ["T0"]


def test_meta_lists_every_status(client: TestClient) -> None:
    meta = client.get("/api/meta").json()
    assert meta["statuses"] == list(RequestStatus)
    assert meta["pageSizes"] == [5, 10, 15, 20]


def test_unexpected_error_becomes_analytics_error(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def broken(*_args: object) -> None:
        raise RuntimeError("secret narration 12345")

    monkeypatch.setattr(runner, "STAGES", [("validate", broken)])
    body = _submit(client, make_pdf())
    assert (body["status"], body["subStatus"]) == ("ERRORED", "ANALYTICS_ERROR")
    assert body["files"][0]["errorReason"] == "INTERNAL_ERROR"
    assert "RuntimeError" in caplog.text and "secret" not in caplog.text


def test_interrupted_jobs_resume_until_attempts_run_out(
    client: TestClient, settings: Settings
) -> None:
    run_id = _submit(client, make_pdf())["runId"]
    sessions = client.app.state.sessions  # type: ignore[attr-defined]

    def interrupt(attempts: int) -> int:
        with sessions() as session:
            job = session.query(Job).one()
            job.status, job.attempts = JobStatus.RUNNING, attempts
            session.query(AnalysisRequest).one().status = RequestStatus.INITIATED
            session.commit()
            return int(job.id)

    job_id = interrupt(attempts=1)
    assert runner.recover_jobs(sessions, settings) == [job_id]
    runner.run_job(job_id, sessions, settings)
    assert client.get(f"{URL}/{run_id}").json()["status"] == "COMPLETED"

    interrupt(attempts=settings.max_job_attempts)
    assert runner.recover_jobs(sessions, settings) == []
    assert client.get(f"{URL}/{run_id}").json()["subStatus"] == SubStatus.ANALYTICS_ERROR


def test_unknown_request_is_404(client: TestClient) -> None:
    assert client.get(f"{URL}/SL-NOPE").status_code == 404
    assert client.get(f"{URL}/SL-NOPE/errors").status_code == 404


def test_password_in_the_file_name_opens_a_locked_file(client: TestClient) -> None:
    pdf = make_pdf("t", password="secret")
    for name, opened in [
        ("AccountStatement_password_secret.pdf", True),
        ("AccountStatement_password _ secret.pdf", True),
        ("AccountStatement_1-pass_secret.pdf", True),
        ("AccountStatement -password-secret.pdf", True),
        ("AccountStatement_password_wrong.pdf", False),
    ]:
        reason = _submit(client, pdf, names=[name])["files"][0]["errorReason"]
        assert (reason != "PASSWORD_PROTECTED") is opened, name


def test_the_list_of_banks_says_how_well_each_is_read(client: TestClient) -> None:
    banks = client.get("/api/banks").json()
    assert banks == sorted(banks, key=lambda bank: bank["name"])
    assert all(bank["verified"] <= bank["tested"] for bank in banks)
    levels = {bank["level"] for bank in banks}
    assert levels <= {"VERIFIED", "PARTIAL", "FAILING", "UNTESTED"}
    assert all((bank["level"] == "UNTESTED") == (bank["tested"] == 0) for bank in banks)
