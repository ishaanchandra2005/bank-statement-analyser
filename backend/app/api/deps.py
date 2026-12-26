from collections.abc import Iterator
from typing import Annotated, cast

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from app.db import SessionFactory
from app.settings import Settings


def get_settings(request: Request) -> Settings:
    return cast(Settings, request.app.state.settings)


def get_session_factory(request: Request) -> SessionFactory:
    return cast(SessionFactory, request.app.state.sessions)


SettingsDep = Annotated[Settings, Depends(get_settings)]
SessionFactoryDep = Annotated[SessionFactory, Depends(get_session_factory)]


def get_session(sessions: SessionFactoryDep) -> Iterator[Session]:
    with sessions() as session:
        yield session


def get_current_user(settings: SettingsDep) -> str:
    """The app has no login. Replace this one function to add one."""
    return settings.user


SessionDep = Annotated[Session, Depends(get_session)]
UserDep = Annotated[str, Depends(get_current_user)]
