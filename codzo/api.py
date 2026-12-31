"""Walkwel assessment platform and authenticated compiler API (FastAPI).

    GET  /api/health                 sandbox reachability + version
    GET  /api/languages              supported languages
    /api/platform/*                  candidate and administrator workflows
    GET  /api/problems               administrator-only compiler problem list
    POST /api/submissions            administrator-only synchronous compiler check
    GET  /                           Walkwel web application
    GET  /playground                 administrator-only compiler playground

Run locally:  uvicorn codzo.api:app --reload   (or `docker compose up`)
"""

from __future__ import annotations

from contextlib import asynccontextmanager
import asyncio
import json
import logging
import os
from pathlib import Path
from typing import Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from . import __version__, codegen
from .config import Settings
from .judge import Judge
from .languages import LANGUAGES
from .models import SubmissionResult
from .problems import Problem, ProblemStore
from .sandbox import GoJudge, SandboxError
from .platform.database import Database
from .platform.security import bootstrap, require_admin, validate_origin
from .platform.router import router as platform_router
from .platform.aptitude import router as aptitude_router
from .platform.invitations import router as invitations_router
from .platform.assessment_copy import router as assessment_copy_router
from .platform.mail_settings import router as mail_settings_router
from .platform.onboarding import router as onboarding_router
from .platform.onboarding_admin import router as onboarding_admin_router
from .platform.proctoring import router as proctoring_router
from .platform.problem_studio import router as problem_studio_router
from .platform.media_compaction import MediaCompactor, router as media_compaction_router
from .platform.worker import EvaluationWorkers
from .platform.written_grading import WrittenGrader

STATIC = Path(__file__).resolve().parent / "static"
MAX_CODE_CHARS = 64_000


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = Settings.from_env()
    sandbox = GoJudge(settings.sandbox_url, settings.sandbox_token)
    app.state.settings = settings
    app.state.store = ProblemStore(settings.problems_dir)
    app.state.sandbox = sandbox
    app.state.judge = Judge(sandbox, settings)
    app.state.written_grader = WrittenGrader()
    app.state.platform = Database()
    await asyncio.to_thread(app.state.platform.initialize)
    await asyncio.to_thread(bootstrap, app.state.platform)
    app.state.snapshot_cache = {}
    workers = EvaluationWorkers(app)
    if os.getenv("CODZO_WORKER_ENABLED", "true").lower() in {"1", "true", "yes"}:
        workers.start()
    app.state.workers = workers
    # Background snapshot compression runs where the snapshots are stored (this API
    # process), in its own low-priority child process; CODZO_MEDIA_COMPACTION=off disables it.
    compactor = MediaCompactor(app)
    compactor.start()
    app.state.media_compactor = compactor
    try:
        yield
    finally:
        await compactor.stop()
        await workers.stop()
        await sandbox.close()
        app.state.platform.close()


app = FastAPI(title="Walkwel Technology Assessments", version=__version__, lifespan=lifespan)
app.add_middleware(GZipMiddleware, minimum_size=1000, compresslevel=5)
# Before the platform router: its POST /admin/assessments/{id}/{action} (publish, close,
# archive) would otherwise capture POST /admin/assessments/{id}/invitations.
app.include_router(invitations_router)
app.include_router(assessment_copy_router)
app.include_router(mail_settings_router)
app.include_router(onboarding_router)
app.include_router(onboarding_admin_router)
app.include_router(platform_router)
app.include_router(aptitude_router)
app.include_router(proctoring_router)
app.include_router(problem_studio_router)
app.include_router(media_compaction_router)
app.mount("/assets", StaticFiles(directory=STATIC / "app" / "assets", check_dir=False), name="platform-assets")

LARGE_BODY_PATHS = {"/api/platform/admin/problems/import", "/api/platform/admin/problems/preview",
                    "/api/platform/admin/aptitude/import", "/api/platform/admin/aptitude/import/preview"}


def body_limit(path: str) -> int:
    # Problem imports and problem studio drafts (inline tests up to the 8 MiB pack limit).
    if path in LARGE_BODY_PATHS or (path.startswith("/api/platform/admin/problems/") and path.endswith(("/studio", "/check", "/run"))):
        return 8 * 1024 * 1024
    if path.startswith("/api/platform/admin/aptitude/questions"):
        return 1024 * 1024  # questions may carry a figure image
    if path.startswith("/api/platform/admin/assessments/") and path.endswith(("/invitations/preview", "/invitations/import")):
        return 2 * 1024 * 1024  # an invitation list (2,000 students, UTF-16 at worst)
    if path.startswith("/api/platform/onboarding/"):
        # One document (up to 10 MB, the web server's own limit), or a long form's answers.
        return 10 * 1024 * 1024 if path == "/api/platform/onboarding/files" else 1024 * 1024
    if path.startswith("/api/platform/admin/onboarding/config/"):
        return 5 * 1024 * 1024  # the company brief carries its photos
    return 256 * 1024


@app.middleware("http")
async def platform_request_guards(request: Request, call_next):
    try:
        validate_origin(request)
    except HTTPException as exc:
        return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)
    # Bound imports and every other body before JSON decoding. Checking the stream
    # also covers chunked requests with no Content-Length header.
    if request.method in {"POST", "PUT", "PATCH"}:
        limit = body_limit(request.url.path)
        body = bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body) > limit:
                return JSONResponse({"detail": "Request body exceeds the allowed size"}, status_code=413)
        request._body = bytes(body)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["X-Frame-Options"] = "DENY"
    # Camera and screen capture are allowed for this origin only (proctoring snapshots
    # with explicit candidate consent); microphone and location stay disabled.
    response.headers["Permissions-Policy"] = "camera=(self), display-capture=(self), fullscreen=(self), microphone=(), geolocation=()"
    response.headers["Content-Security-Policy"] = "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; media-src 'self' blob:; font-src 'self' data:; connect-src 'self'; worker-src 'self' blob:; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(ValueError)
async def invalid_value(request: Request, exc: ValueError):
    return JSONResponse({"detail": str(exc)}, status_code=422)


@app.exception_handler(json.JSONDecodeError)
async def invalid_json(request: Request, exc: json.JSONDecodeError):
    return JSONResponse({"detail": "The request must contain valid JSON"}, status_code=422)


@app.exception_handler(SQLAlchemyError)
async def database_unavailable(request: Request, exc: SQLAlchemyError):
    logging.getLogger(__name__).exception("Platform database request failed", exc_info=exc)
    return JSONResponse({"detail": "The platform is temporarily busy. Please retry; your saved work is retained."}, status_code=503, headers={"Retry-After": "2"})


@app.get("/api/ready")
def readiness(request: Request):
    with request.app.state.platform.sessions() as db:
        db.execute(text("SELECT 1"))
    return {"status": "ok"}


class SubmissionRequest(BaseModel):
    problem_id: str
    language: Literal["c", "cpp", "java", "python"]
    code: str = Field(max_length=MAX_CODE_CHARS)
    mode: Literal["run", "submit"] = "submit"
    # e.g. [{"nums": [1, 2, 3], "target": 5}] - judged against the reference solution
    custom_inputs: list[dict[str, Any]] | None = Field(default=None, max_length=10)
    stop_on_failure: bool = False


def _problem(request: Request, problem_id: str) -> Problem:
    try:
        return request.app.state.store.get(problem_id)
    except KeyError:
        raise HTTPException(404, f"unknown problem {problem_id!r}") from None


def _summary(p: Problem) -> dict[str, Any]:
    return {
        "id": p.id,
        "title": p.title,
        "difficulty": p.difficulty,
        "category": p.category,
        "tags": p.tags,
        "languages": p.languages,
        "examples": len(p.examples),
        "hidden_tests": len(p.hidden),
    }


@app.get("/api/health")
async def health(request: Request) -> dict[str, Any]:
    try:
        version = await request.app.state.sandbox.version()
    except SandboxError as e:
        raise HTTPException(503, str(e)) from e
    return {"status": "ok", "judge": __version__, "sandbox": version.get("buildVersion"), "problems": len(request.app.state.store.list())}


@app.get("/api/languages")
async def languages() -> list[dict[str, Any]]:
    return [{"id": lang.id, "name": lang.name, "extension": lang.extension} for lang in LANGUAGES.values()]


@app.get("/api/problems", dependencies=[Depends(require_admin)])
async def problems(request: Request) -> list[dict[str, Any]]:
    return [_summary(p) for p in request.app.state.store.list()]


@app.get("/api/problems/{problem_id}", dependencies=[Depends(require_admin)])
async def problem(request: Request, problem_id: str) -> dict[str, Any]:
    p = _problem(request, problem_id)
    sig = p.signature
    return {
        **_summary(p),
        "statement": p.statement,
        "signature": {
            "function": sig.function,
            "params": [{"name": x.name, "type": str(x.type)} for x in sig.params],
            "returns": str(sig.returns),
            "output_param": sig.output_param,
            "structs": {n: [{"name": f.name, "type": str(f.type)} for f in sd.fields] for n, sd in sig.structs.items()},
        },
        "comparator": p.comparator.type,
        "limits": {lang: dict(zip(("time_ms", "memory_mb"), p.limits.for_language(LANGUAGES[lang]))) for lang in p.languages},
        "examples": [
            {"name": ex.name, "input": ex.read_input(), "output": ex.expected(), "explanation": ex.explanation} for ex in p.examples
        ],
        "starter_code": {lang: codegen.starter_code(sig, lang) for lang in p.languages},
        "unsupported_languages": p.unsupported,
    }


@app.post("/api/submissions", response_model=SubmissionResult, dependencies=[Depends(require_admin)])
async def submit(request: Request, body: SubmissionRequest) -> SubmissionResult:
    p = _problem(request, body.problem_id)
    try:
        return await request.app.state.judge.judge(
            p, body.language, body.code, mode=body.mode, custom_inputs=body.custom_inputs, stop_on_failure=body.stop_on_failure, reveal_hidden=False
        )
    except SandboxError as e:
        raise HTTPException(503, f"sandbox unavailable: {e}") from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


# One single-page app: "/" is the candidate sign-in, "/admin" the administrator sign-in, and
# "/onboarding/<link>" a selected candidate's joining form.
@app.get("/", include_in_schema=False)
@app.get("/admin", include_in_schema=False)
@app.get("/onboarding", include_in_schema=False)
@app.get("/onboarding/{token}", include_in_schema=False)
async def platform_home() -> FileResponse:
    index = STATIC / "app" / "index.html"
    if not index.exists():
        raise HTTPException(503, "Platform UI assets are not built. Run npm install and npm run build in frontend/.")
    return FileResponse(index)


@app.get("/playground", include_in_schema=False, dependencies=[Depends(require_admin)])
async def playground() -> FileResponse:
    return FileResponse(STATIC / "index.html")
