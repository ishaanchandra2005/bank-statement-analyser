import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.api import auth, institutions, meta, reports, requests
from app.api.deps import get_account
from app.db import Base, SessionFactory, build_engine, build_session_factory
from app.pipeline.runner import recover_jobs, run_job
from app.schemas import ErrorResponse, FieldError
from app.services.accounts import ensure_super_admin
from app.services.captcha import Captcha
from app.services.errors import InputRejected
from app.services.uploads import validation_messages
from app.settings import Settings


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        settings.upload_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        engine = build_engine(settings.resolved_database_url)
        Base.metadata.create_all(engine)
        app.state.settings = settings
        app.state.sessions = build_session_factory(engine)
        app.state.captcha = Captcha()
        with app.state.sessions() as session:
            ensure_super_admin(session, settings)
        _resume_jobs(app.state.sessions, settings)
        yield
        engine.dispose()

    app = FastAPI(title="Astra Analyzer", lifespan=lifespan)
    # Only answer to the names in the settings (local ones unless the app is shared), so a
    # website cannot reach the API by DNS rebinding.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_hosts)
    app.add_exception_handler(InputRejected, _input_rejected)
    app.add_exception_handler(RequestValidationError, _request_invalid)
    app.include_router(auth.router)
    app.include_router(auth.users)
    # Everything else is for signed-in users only.
    for router in (requests.router, reports.router, meta.router, institutions.router):
        app.include_router(router, dependencies=[Depends(get_account)])
    if settings.web_dir:
        _serve_pages(app, settings.web_dir.resolve())
    return app


def _serve_pages(app: FastAPI, web_dir: Path) -> None:
    """The built web app: its files as they are, and the one page for every other address."""

    @app.get("/{path:path}", include_in_schema=False)
    def page(path: str) -> FileResponse:
        if path.startswith("api/"):
            raise HTTPException(status_code=404)
        file = (web_dir / path).resolve()
        if path and file.is_file() and file.is_relative_to(web_dir):
            return FileResponse(file)
        return FileResponse(web_dir / "index.html", headers={"Cache-Control": "no-cache"})


def _resume_jobs(sessions: SessionFactory, settings: Settings) -> None:
    job_ids = recover_jobs(sessions, settings)

    def run_all() -> None:
        for job_id in job_ids:
            run_job(job_id, sessions, settings)

    if job_ids:
        threading.Thread(target=run_all, name="resume-jobs", daemon=True).start()


def _error_response(errors: list[FieldError]) -> JSONResponse:
    return JSONResponse(ErrorResponse(errors=errors).model_dump(by_alias=True), status_code=422)


async def _input_rejected(_request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, InputRejected)
    return _error_response(exc.errors)


async def _request_invalid(_request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)
    return _error_response(validation_messages(exc.errors()))


app = create_app()
