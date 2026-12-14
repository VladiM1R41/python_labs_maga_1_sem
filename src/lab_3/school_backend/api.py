import asyncio
from contextlib import AsyncExitStack, asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, Header, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict

from school_lab.errors import SubmissionError
from school_lab.models import Submission
from school_lab.reports import AnalysisReport
from school_lab.validation import SubmissionInput

from school_reliability.decisions import Outcome, TeacherDecision
from school_reliability.diagnostics import configure_logging
from .analysis import Catalog
from .auth import Principal, load_principals
from .database import database_sessions, database_url
from .jobs import AnalysisJob, JobError, Status
from .postgres import PostgresRepository
from .service import JobService


class AnalysisRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    analyzer_id: str


class DecisionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    outcome: Outcome
    rationale: str | None = None


class Feedback(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    outcome: Outcome
    rationale: str | None
    created_at: datetime


class Receipt(BaseModel):
    status: str
    submission_id: str
    submission_hash: str


class JobView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    job_id: str
    submission_id: str
    submission_hash: str
    analyzer_id: str
    analyzer_version: str
    config_hash: str
    status: Status
    attempt_no: int
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    error_code: str | None
    error_message: str | None


async def current_user(request: Request, credentials: Annotated[
        HTTPAuthorizationCredentials | None, Depends(HTTPBearer(auto_error=False))]) -> Principal:
    principal = request.app.state.principals.get(credentials.credentials) if credentials else None
    if principal is None:
        raise JobError("unauthorized", "Требуется действующий Bearer-токен")
    return principal


async def current_service(request: Request) -> JobService:
    startup = getattr(request.app.state, "startup", None)
    if startup is not None and (not startup.done() or startup.exception() is not None):
        raise JobError("closed", "Исполнитель ещё не готов")
    return request.app.state.service


User = Annotated[Principal, Depends(current_user)]
Service = Annotated[JobService, Depends(current_service)]


async def visible_submission(submission_id: str, user: User, service: Service) -> Submission:
    item = await service.get_submission(submission_id)
    if not user.can_view(item):
        raise JobError("not_found", "Объект не найден")
    return item


async def visible_job(job_id: str, user: User, service: Service) -> AnalysisJob:
    job = await service.get_job(job_id)
    await visible_submission(job.submission_id, user, service)
    return job


async def visible_report(report_id: str, user: User, service: Service) -> str:
    item = await service.report_owner(report_id)
    if not user.can_view(item):
        raise JobError("not_found", "Объект не найден")
    return report_id


async def teacher_report(report_id: Annotated[str, Depends(visible_report)], user: User) -> str:
    if user.role != "teacher":
        raise JobError("forbidden", "Требуются права преподавателя")
    return report_id


def create_app(service: JobService | None = None,
               principals: dict[str, Principal] | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.principals = load_principals() if principals is None else principals
        async with AsyncExitStack() as stack:
            executor = service
            if executor is None:
                configure_logging()
                sessions = await stack.enter_async_context(database_sessions(database_url()))
                executor = JobService(PostgresRepository(sessions), Catalog.load(Path("data")))
                # Health-маршруты доступны и во время восстановления.
                app.state.service = executor
                app.state.startup = asyncio.create_task(stack.enter_async_context(executor))
                try:
                    yield
                finally:
                    await app.state.startup
            else:
                app.state.service = await stack.enter_async_context(executor)
                yield

    app = FastAPI(title="Анализ учебных работ", lifespan=lifespan)

    @app.exception_handler(JobError)
    async def job_error(request: Request, exc: JobError) -> JSONResponse:
        status = {"unauthorized": 401, "forbidden": 403, "not_found": 404, "conflict": 409,
                  "queue_full": 429, "unavailable": 503, "closed": 503, "invalid_request": 422}.get(exc.code, 500)
        message = "Объект не найден" if status == 404 else str(exc)
        headers = {"WWW-Authenticate": "Bearer"} if status == 401 else {}
        return JSONResponse({"code": exc.code, "message": message}, status, headers=headers)

    @app.exception_handler(RequestValidationError)
    async def invalid_input(request: Request, exc: RequestValidationError) -> JSONResponse:
        issue = exc.errors()[0]
        field = ".".join(map(str, issue["loc"]))
        return JSONResponse({"code": "invalid_request", "field": field,
                             "message": "Проверьте параметры запроса"}, 422)

    @app.exception_handler(SubmissionError)
    async def submission_error(request: Request, exc: SubmissionError) -> JSONResponse:
        return JSONResponse(exc.to_dict(), 409 if exc.code == "conflict" else 422)

    @app.post("/submissions", status_code=201)
    async def submit(payload: SubmissionInput, user: User, service: Service, response: Response) -> Receipt:
        if user.role != "student" or user.user_id != payload.student_id:
            raise JobError("forbidden", "Разрешена только сдача своей работы")
        fields = (*payload.model_dump().values(), *payload.ai_declaration.model_dump().values())
        if ("/" in payload.submission_id or payload.submission_id in {".", ".."}
                or len(payload.submission_id) > 200
                or any(isinstance(v, str) and "\x00" in v for v in fields)):
            raise JobError("invalid_request", "Недопустимый идентификатор или нулевой символ")
        try:
            accepted = await service.submit(payload)
        except SubmissionError as exc:
            if exc.code == "conflict":
                await visible_submission(payload.submission_id, user, service)
            raise
        if accepted.status == "duplicate":
            response.status_code = 200
        return Receipt(status=accepted.status, submission_id=payload.submission_id,
                       submission_hash=accepted.content_hash)

    @app.post("/submissions/{submission_id}/analysis", status_code=202, response_model=JobView)
    async def enqueue(item: Annotated[Submission, Depends(visible_submission)],
                      payload: AnalysisRequest, user: User, service: Service,
                      key: Annotated[str, Header(alias="Idempotency-Key", max_length=200)]) -> AnalysisJob:
        return await service.enqueue(item.submission_id, payload.analyzer_id, user=user.user_id,
                                     idempotency_key=key)

    @app.get("/jobs/{job_id}", response_model=JobView)
    async def status(job: Annotated[AnalysisJob, Depends(visible_job)]) -> AnalysisJob:
        return job

    @app.get("/submissions/{submission_id}/reports")
    async def reports(item: Annotated[Submission, Depends(visible_submission)],
                      service: Service) -> list[AnalysisReport]:
        return await service.get_reports(item.submission_id)

    @app.post("/jobs/{job_id}/cancel", response_model=JobView)
    async def cancel(job: Annotated[AnalysisJob, Depends(visible_job)], service: Service) -> AnalysisJob:
        return await service.cancel(job.job_id)

    @app.post("/reports/{report_id}/decisions", status_code=201)
    async def decide(report_id: Annotated[str, Depends(teacher_report)], payload: DecisionInput,
                     user: User, service: Service) -> TeacherDecision:
        try:
            decision = TeacherDecision(report_id, user.user_id, payload.outcome, payload.rationale)
        except ValueError as exc:
            raise JobError("invalid_request", str(exc)) from None
        await service.decide(decision)
        return decision

    @app.get("/reports/{report_id}/decisions")
    async def history(report_id: Annotated[str, Depends(teacher_report)],
                      service: Service) -> list[TeacherDecision]:
        return await service.history(report_id)

    @app.get("/reports/{report_id}/feedback")
    async def feedback(report_id: Annotated[str, Depends(visible_report)], service: Service) -> Feedback | None:
        decisions = await service.history(report_id)
        return Feedback.model_validate(decisions[-1]) if decisions else None

    @app.get("/health/live")
    async def live() -> dict:
        return {"live": True}

    @app.get("/health/ready")
    async def ready(request: Request) -> JSONResponse:
        ok = await request.app.state.service.ready()
        return JSONResponse({"ready": ok}, 200 if ok else 503)

    @app.get("/diagnostics/summary")
    async def diagnostics(user: User, service: Service) -> dict:
        if user.role != "teacher":
            raise JobError("forbidden", "Требуются права преподавателя")
        return await service.diagnostics(user.assignments)

    return app
