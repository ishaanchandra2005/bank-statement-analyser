from datetime import timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from app.db import utc_now
from app.main import create_app
from app.services import accounts
from app.services.captcha import ALPHABET, Captcha, draw_code
from app.settings import Settings
from tests.conftest import PASSWORD

LOGIN = "/api/auth/login"
ADMIN = {"email": "Admin.One@example.com", "name": "Admin One", "password": "another-secret-22"}


def _form(settings: Settings, password: str = PASSWORD) -> dict[str, str]:
    return {"email": settings.super_admin_email, "password": password}


def test_nothing_but_signing_in_answers_a_visitor(visitor: TestClient) -> None:
    for url in ("/api/requests", "/api/meta", "/api/banks", "/api/institutions", "/api/users"):
        assert visitor.get(url).status_code == 401, url
    assert visitor.get("/api/auth/me").status_code == 401
    assert visitor.get("/api/requests/SL-NONE/report").status_code == 401
    assert visitor.post("/api/requests").status_code == 401


def test_signing_in_and_out(visitor: TestClient, settings: Settings) -> None:
    response = visitor.post(LOGIN, json=_form(settings))
    assert response.json()["role"] == "SUPER_ADMIN"
    cookie = response.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie
    assert visitor.get("/api/auth/me").json()["email"] == settings.super_admin_email
    assert visitor.post("/api/auth/logout").status_code == 204
    assert visitor.get("/api/auth/me").status_code == 401


def test_the_same_answer_for_a_wrong_password_and_an_unknown_email(
    visitor: TestClient, settings: Settings
) -> None:
    wrong = visitor.post(LOGIN, json=_form(settings, "not-the-password"))
    unknown = visitor.post(LOGIN, json={"email": "nobody@example.com", "password": PASSWORD})
    assert wrong.status_code == unknown.status_code == 422
    assert wrong.json() == unknown.json()


def test_five_wrong_passwords_lock_the_account(visitor: TestClient, settings: Settings) -> None:
    for _ in range(5):
        assert visitor.post(LOGIN, json=_form(settings, "wrong-password")).status_code == 422
    locked = visitor.post(LOGIN, json=_form(settings))
    assert locked.status_code == 422
    assert "locked" in locked.json()["errors"][0]["message"]
    with visitor.app.state.sessions() as session:  # type: ignore[attr-defined]
        user = accounts.find_user(session, settings.super_admin_email)
        assert user is not None
        user.locked_until = utc_now() - timedelta(minutes=1)
        session.commit()
    assert visitor.post(LOGIN, json=_form(settings)).status_code == 200


def test_the_picture_code_is_checked_first_and_works_once(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path, super_admin_password=PASSWORD)
    with TestClient(create_app(settings)) as visitor:
        captcha: Captcha = visitor.app.state.captcha  # type: ignore[attr-defined]

        def sign_in(answer: str | None = None, password: str = PASSWORD) -> int:
            challenge = visitor.get("/api/auth/captcha").json()
            assert challenge["image"].startswith("data:image/svg+xml;base64,")
            code = captcha.peek(challenge["id"])
            assert code is not None
            form = _form(settings, password) | {
                "captchaId": challenge["id"],
                "captchaAnswer": code.lower() if answer is None else answer,
            }
            status = visitor.post(LOGIN, json=form).status_code
            assert visitor.post(LOGIN, json=form).status_code == 422  # the code is used up
            return status

        # Wrong codes, however many, do not lock the account.
        for _ in range(7):
            assert sign_in(answer="?????", password="wrong-password") == 422
        assert sign_in() == 200


def test_the_picture_never_holds_the_code_as_text() -> None:
    picture = draw_code(ALPHABET[:5])
    assert "<text" not in picture and ALPHABET[:5] not in picture
    expired = Captcha(now=lambda: utc_now() - timedelta(minutes=6))
    challenge = expired.issue()
    code = expired.peek(challenge.id)
    assert code is not None
    live = Captcha()
    live._live = expired._live
    assert not live.verify(challenge.id, code)


def test_only_the_super_admin_manages_users(client: TestClient, settings: Settings) -> None:
    created = client.post("/api/users", json=ADMIN)
    assert created.status_code == 201
    admin = created.json()
    assert admin["role"] == "ADMIN" and admin["email"] == "admin.one@example.com"
    assert client.post("/api/users", json=ADMIN).status_code == 422  # the email is taken
    short = ADMIN | {"email": "two@example.com", "password": "short"}
    assert client.post("/api/users", json=short).status_code == 422
    assert [user["role"] for user in client.get("/api/users").json()] == ["SUPER_ADMIN", "ADMIN"]

    with TestClient(client.app) as other:
        form = {"email": ADMIN["email"], "password": ADMIN["password"]}
        assert other.post(LOGIN, json=form).json()["role"] == "ADMIN"
        assert other.get("/api/requests").status_code == 200
        assert other.get("/api/users").status_code == 403
        assert other.post("/api/users", json=ADMIN).status_code == 403
        assert other.patch(f"/api/users/{admin['id']}", json={"active": True}).status_code == 403

        # A new password from the Super Admin signs the Admin out everywhere.
        change = {"password": "a-third-secret-333"}
        assert client.patch(f"/api/users/{admin['id']}", json=change).status_code == 200
        assert other.get("/api/auth/me").status_code == 401
        assert other.post(LOGIN, json=form).status_code == 422
        assert other.post(LOGIN, json=form | change).status_code == 200

        assert client.patch(f"/api/users/{admin['id']}", json={"active": False}).status_code == 200
        assert other.get("/api/auth/me").status_code == 401
        assert other.post(LOGIN, json=form | change).status_code == 422

    me = client.get("/api/auth/me").json()
    assert client.patch(f"/api/users/{me['id']}", json={"active": False}).status_code == 422


def test_changing_your_own_password(client: TestClient, settings: Settings) -> None:
    new = "a-new-password-4444"
    wrong = {"current": "not-it", "password": new}
    assert client.post("/api/auth/password", json=wrong).status_code == 422
    assert (
        client.post("/api/auth/password", json={"current": PASSWORD, "password": new}).status_code
        == 204
    )
    with TestClient(client.app) as other:
        assert other.post(LOGIN, json=_form(settings)).status_code == 422
        assert other.post(LOGIN, json=_form(settings, new)).status_code == 200


def test_the_first_password_goes_to_a_private_file(tmp_path: Path) -> None:
    with TestClient(create_app(Settings(data_dir=tmp_path, captcha=False))) as visitor:
        note = tmp_path / "first_login.txt"
        assert note.stat().st_mode & 0o777 == 0o600
        password = next(
            line.split(": ", 1)[1]
            for line in note.read_text().splitlines()
            if line.startswith("Password")
        )
        form = {"email": "superadmin@finvesco.com", "password": password}
        assert visitor.post(LOGIN, json=form).status_code == 200
        assert accounts.password_matches(password, accounts.hash_password(password))


def test_the_shared_app_serves_its_pages_and_keeps_to_its_folder(tmp_path: Path) -> None:
    web = tmp_path / "web"
    (web / "assets").mkdir(parents=True)
    (web / "index.html").write_text("<p>app</p>")
    (web / "assets" / "app.js").write_text("js")
    (tmp_path / "secret.txt").write_text("no")
    settings = Settings(
        data_dir=tmp_path, captcha=False, web_dir=web, allowed_hosts=["shared.test"]
    )
    with TestClient(create_app(settings), base_url="http://shared.test") as visitor:
        assert visitor.get("/").text == "<p>app</p>"
        assert visitor.get("/requests/SL-1").text == "<p>app</p>"  # the page handles its own paths
        assert visitor.get("/assets/app.js").text == "js"
        assert visitor.get("/%2e%2e/secret.txt").text == "<p>app</p>"
        assert visitor.get("/api/nothing").status_code == 404
        assert visitor.get("/api/requests").status_code == 401
    with TestClient(create_app(settings)) as stranger:  # reached by another name
        assert stranger.get("/").status_code == 400
