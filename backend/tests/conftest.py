from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.db import Base, build_engine, build_session_factory
from app.main import create_app
from app.services.institution_seed import read_registry, seed_institutions
from app.settings import Settings

PASSWORD = "synthetic-password-1"


@pytest.fixture(autouse=True)
def no_learned_categories(monkeypatch: pytest.MonkeyPatch) -> None:
    """The model file exists only where it was trained; tests must not depend on it."""
    monkeypatch.setattr("app.pipeline.categorize.load_model", lambda: None)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(data_dir=tmp_path, super_admin_password=PASSWORD, captcha=False)


@pytest.fixture
def session(settings: Settings) -> Iterator[Session]:
    engine = build_engine(settings.resolved_database_url)
    Base.metadata.create_all(engine)
    with build_session_factory(engine)() as session:
        yield session
    engine.dispose()


@pytest.fixture
def visitor(settings: Settings) -> Iterator[TestClient]:
    """A client that has not signed in."""
    with TestClient(create_app(settings)) as client:
        yield client


@pytest.fixture
def client(visitor: TestClient, settings: Settings) -> TestClient:
    """A client signed in as the Super Admin."""
    form = {"email": settings.super_admin_email, "password": PASSWORD}
    assert visitor.post("/api/auth/login", json=form).status_code == 200
    return visitor


@pytest.fixture
def registry(client: TestClient, settings: Settings) -> TestClient:
    """A client whose database holds the full registry, with HDFC Bank marked as supported."""
    with client.app.state.sessions() as session:  # type: ignore[attr-defined]
        seed_institutions(session, read_registry(settings.registry_csv), {"HDFC-FIP"})
    return client
