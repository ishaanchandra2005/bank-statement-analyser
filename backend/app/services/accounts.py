"""Users, their passwords and their signed-in sessions."""

import base64
import hashlib
import hmac
import secrets
from datetime import datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.db import utc_now
from app.enums import Role
from app.models import LoginSession, User
from app.services.errors import InputRejected
from app.settings import Settings

MIN_PASSWORD = 10
# scrypt's cost: about 16 MB and a tenth of a second for each check
SCRYPT = {"n": 2**14, "r": 8, "p": 1}
WRONG = "The email or the password is wrong."


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, dklen=32, **SCRYPT)
    return f"scrypt${base64.b64encode(salt).decode()}${base64.b64encode(digest).decode()}"


def password_matches(password: str, stored: str) -> bool:
    try:
        _, salt, digest = stored.split("$")
        expected = base64.b64decode(digest)
        given = hashlib.scrypt(
            password.encode(), salt=base64.b64decode(salt), dklen=len(expected), **SCRYPT
        )
    except ValueError:
        return False
    return hmac.compare_digest(given, expected)


# Checked when no such user exists, so that the answer takes as long either way.
_NO_USER = hash_password(secrets.token_hex(16))


def check_new_password(password: str, field: str = "password") -> None:
    if len(password) < MIN_PASSWORD:
        raise InputRejected.single(field, f"Use at least {MIN_PASSWORD} characters.")


def find_user(session: Session, email: str) -> User | None:
    return session.scalar(select(User).where(User.email == email.strip().lower()))


def ensure_super_admin(session: Session, settings: Settings) -> None:
    """On the first start there is nobody to sign in as: make the one Super Admin.

    Its password comes from the settings. If none is set, a random one is written to a file
    in the data folder that only the owner can read, and never printed.
    """
    if session.scalar(select(User).where(User.role == Role.SUPER_ADMIN)):
        return
    password = settings.super_admin_password
    if not password:
        password = secrets.token_urlsafe(12)
        note = settings.data_dir / "first_login.txt"
        note.touch(mode=0o600)
        note.chmod(0o600)
        note.write_text(
            f"Astra Analyzer, first sign-in\nEmail: {settings.super_admin_email}\n"
            f"Password: {password}\nChange it after signing in, then delete this file.\n"
        )
    session.add(
        User(
            email=settings.super_admin_email.strip().lower(),
            name="Super Admin",
            role=Role.SUPER_ADMIN,
            password_hash=hash_password(password),
        )
    )
    session.commit()


def sign_in(session: Session, settings: Settings, email: str, password: str) -> tuple[User, str]:
    """The user and a new session token, or InputRejected. Wrong passwords lock the account."""
    user = find_user(session, email)
    now = utc_now()
    if user is None or not user.active:
        password_matches(password, _NO_USER)
        raise InputRejected.single("password", WRONG)
    if user.locked_until and user.locked_until > now:
        minutes = max(1, round((user.locked_until - now).total_seconds() / 60))
        raise InputRejected.single(
            "password", f"This account is locked. Try again in {minutes} minutes."
        )
    if not password_matches(password, user.password_hash):
        user.wrong_passwords += 1
        if user.wrong_passwords >= settings.max_wrong_passwords:
            user.wrong_passwords = 0
            user.locked_until = now + timedelta(minutes=settings.lock_minutes)
        session.commit()
        raise InputRejected.single("password", WRONG)
    user.wrong_passwords = 0
    user.locked_until = None
    user.last_login_at = now
    session.execute(delete(LoginSession).where(LoginSession.expires_at < now))
    token = secrets.token_urlsafe(32)
    session.add(
        LoginSession(
            token_hash=_token_hash(token),
            user_id=user.id,
            expires_at=now + timedelta(hours=settings.session_hours),
        )
    )
    session.commit()
    return user, token


def user_of(session: Session, token: str | None, now: datetime | None = None) -> User | None:
    if not token:
        return None
    login = session.scalar(
        select(LoginSession).where(LoginSession.token_hash == _token_hash(token))
    )
    if login is None or login.expires_at < (now or utc_now()):
        return None
    user = session.get(User, login.user_id)
    return user if user and user.active else None


def sign_out(session: Session, token: str | None) -> None:
    if token:
        session.execute(delete(LoginSession).where(LoginSession.token_hash == _token_hash(token)))
        session.commit()


def sign_out_everywhere(session: Session, user: User) -> None:
    session.execute(delete(LoginSession).where(LoginSession.user_id == user.id))


def _token_hash(token: str) -> str:
    # Only the hash is stored: a copy of the database does not let anyone in.
    return hashlib.sha256(token.encode()).hexdigest()
