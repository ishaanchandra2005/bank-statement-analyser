import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.api import institutions, meta, reports, requests
from app.db import Base, SessionFactory, build_engine, build_session_factory
from app.pipeline.runner import recover_jobs, run_job
from app.schemas import ErrorResponse, FieldError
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
        _resume_jobs(app.state.sessions, settings)
        yield
        engine.dispose()

    app = FastAPI(title="Astra Analyzer", lifespan=lifespan)
    # Only answer to local host names, so a website cannot reach the API by DNS rebinding.
    app.add_middleware(
        TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"]
    )
    app.add_exception_handler(InputRejected, _input_rejected)
    app.add_exception_handler(RequestValidationError, _request_invalid)
    app.include_router(requests.router)
    app.include_router(reports.router)
    app.include_router(meta.router)
    app.include_router(institutions.router)
    return app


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
