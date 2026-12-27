from collections.abc import Iterator
from typing import Annotated, cast

from fastapi import Cookie, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.db import SessionFactory
from app.enums import Role
from app.models import User
from app.services import accounts
from app.settings import Settings

COOKIE = "astra_session"


def get_settings(request: Request) -> Settings:
    return cast(Settings, request.app.state.settings)


def get_session_factory(request: Request) -> SessionFactory:
    return cast(SessionFactory, request.app.state.sessions)


SettingsDep = Annotated[Settings, Depends(get_settings)]
SessionFactoryDep = Annotated[SessionFactory, Depends(get_session_factory)]


def get_session(sessions: SessionFactoryDep) -> Iterator[Session]:
    with sessions() as session:
        yield session


SessionDep = Annotated[Session, Depends(get_session)]


def get_account(
    session: SessionDep, token: Annotated[str | None, Cookie(alias=COOKIE)] = None
) -> User:
    """Whoever is signed in. Every route but signing in depends on this."""
    user = accounts.user_of(session, token)
    if user is None:
        raise HTTPException(status_code=401, detail="Sign in to continue.")
    return user


AccountDep = Annotated[User, Depends(get_account)]


def require_super_admin(account: AccountDep) -> User:
    if account.role != Role.SUPER_ADMIN:
        raise HTTPException(status_code=403, detail="Only the Super Admin can do this.")
    return account


def get_current_user(account: AccountDep) -> str:
    """The name recorded as "created by" on a new request."""
    return account.email


UserDep = Annotated[str, Depends(get_current_user)]
