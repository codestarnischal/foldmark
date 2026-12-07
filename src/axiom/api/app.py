"""Foldmark Practice API (v1). Local demo service over the synthetic fixture.

Every private route requires ``Authorization: Bearer <token>`` from the email-code flow and acts
only on the caller's own Practice account. Errors are ``{"error": {code, message, recovery}}``.
There is no route that reaches a broker, places a live order or reads broker credentials.

Run: ``uv run axiom serve`` (binds 127.0.0.1). The same process runs the background engine
(``axiom.api.worker``) and, when the web client has been built, serves it at ``/`` so the app and
the API share one local origin.
"""

# No ``from __future__ import annotations`` here: FastAPI must resolve the ``User`` dependency alias,
# which is local to create_app, from real annotation objects rather than strings.
import logging
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Header, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.base import RequestResponseEndpoint
from starlette.responses import Response

from axiom.api import logs
from axiom.api.config import Settings
from axiom.api.llm import LLMBoundary
from axiom.api.service import (
    AUTOPLAY_MAX_SECONDS,
    AUTOPLAY_MIN_SECONDS,
    FoldmarkService,
    ServiceError,
)
from axiom.api.store import AuthError
from axiom.api.worker import EngineWorker
from axiom.execution.engine import EngineError
from axiom.execution.ledger import ReconciliationError

API_VERSION = "1.0.0"


class EmailBody(BaseModel):
    email: str = Field(max_length=320)


class VerifyBody(BaseModel):
    email: str = Field(max_length=320)
    code: str = Field(max_length=12)


class MailboxBody(BaseModel):
    email: str = Field(max_length=320)
    ticket: str = Field(default="", max_length=128)


class AskBody(BaseModel):
    message: str = Field(min_length=1, max_length=500)


class ConsentBody(BaseModel):
    draft_id: str = Field(max_length=64)
    approval: str = Field(pattern=r"^(REVIEW_FIRST|AUTOMATIC)$")
    confirm: bool = False


class ApproveBody(BaseModel):
    confirm: bool = False
    # The digest of the order sheet the user saw (Ask shows it). With it, the approval is bound
    # to that exact sheet; without it, the existing Practice approval applies unchanged.
    sheet_digest: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


class RunBody(BaseModel):
    run_id: str = Field(pattern=r"^run-[0-9a-f]{12}$")
    confirm: bool = False


class AdvanceBody(BaseModel):
    sessions: int = Field(default=1, ge=1, le=10)


class AutoplayBody(BaseModel):
    enabled: bool
    interval_seconds: int = Field(default=15, ge=AUTOPLAY_MIN_SECONDS, le=AUTOPLAY_MAX_SECONDS)


def create_app(settings: Settings | None = None, llm: LLMBoundary | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    svc = FoldmarkService(settings, llm=llm)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        worker = EngineWorker(svc, settings.worker_tick_seconds) if settings.worker else None
        if worker:
            worker.start()
        try:
            yield
        finally:
            if worker:
                worker.stop()

    app = FastAPI(title="Foldmark Practice API", version=API_VERSION, lifespan=lifespan,
                  description="Demo service on a SYNTHETIC fixture. Simulated money only.")
    app.state.service = svc

    def run(fn: Callable[[], Any]) -> Any:
        with svc.lock:  # one writer at a time; the background engine takes the same lock
            return fn()
    # The Expo web client runs on a different localhost port during development.
    app.add_middleware(CORSMiddleware, allow_origin_regex=r"^http://(localhost|127\.0\.0\.1)(:\d+)?$",
                       allow_methods=["GET", "POST"], allow_headers=["Authorization", "Content-Type"])
    access = logging.getLogger("foldmark.access")

    @app.middleware("http")
    async def _cache_and_access_log(request: Request, call_next: RequestResponseEndpoint) -> Response:
        # Private API responses are never stored by a browser or a shared cache (CloudFront);
        # hashed web bundles are. The access line has no query string and no body (axiom.api.logs).
        started = time.perf_counter()
        response = await call_next(request)
        path = request.url.path
        response.headers["Cache-Control"] = logs.cache_control(path, response.status_code)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        ms = round((time.perf_counter() - started) * 1000, 1)
        access.info("%s %s %d %.1fms", request.method, path, response.status_code, ms,
                    extra={"method": request.method, "path": path, "status": response.status_code, "ms": ms})
        return response

    @app.exception_handler(ServiceError)
    async def _svc_err(_: Request, e: ServiceError) -> JSONResponse:
        return JSONResponse({"error": {"code": e.code, "message": str(e), "recovery": e.recovery}}, e.status)

    @app.exception_handler(AuthError)
    async def _auth_err(_: Request, e: AuthError) -> JSONResponse:
        return JSONResponse({"error": {"code": e.code, "message": str(e), "recovery": ""}}, e.status)

    @app.exception_handler(ReconciliationError)
    async def _recon_err(_: Request, e: ReconciliationError) -> JSONResponse:
        # Fail closed: the ledger did not reconcile; nothing further is processed for the account.
        return JSONResponse({"error": {"code": "RECONCILIATION_FAILED", "message": "account ledger failed its "
                                       "integrity check; actions are blocked", "recovery": "contact support"}}, 503)

    @app.exception_handler(EngineError)
    async def _engine_err(_: Request, e: EngineError) -> JSONResponse:
        return JSONResponse({"error": {"code": "ENGINE_REFUSED", "message": str(e), "recovery": ""}}, 409)

    def user(authorization: Annotated[str | None, Header()] = None) -> str:
        if not authorization or not authorization.startswith("Bearer "):
            raise AuthError("UNAUTHENTICATED", "sign in first", 401)
        token = authorization.removeprefix("Bearer ").strip()
        run(svc.refuse_during_incident)  # a clear state, not "sign in again", while shut down
        return str(run(lambda: svc.store.session_user(token)))

    User = Annotated[str, Depends(user)]

    @app.get("/v1/health")
    def health() -> dict[str, Any]:
        status = "halted" if svc.halted else "incident" if run(svc.store.incident) else "ok"
        return {"status": status, "api_version": API_VERSION,
                "environment": settings.environment, "mode": "PRACTICE", "evidence": "SYNTHETIC",
                "live_trading": False, "engine": run(svc.engine_health),
                "web_client": settings.web_dir is not None, "public_demo": settings.public_demo}

    # -- auth ------------------------------------------------------------------------------------
    @app.post("/v1/auth/request-code")
    def request_code(body: EmailBody) -> dict[str, Any]:
        return run(lambda: svc.request_code(body.email))

    @app.post("/v1/auth/verify")
    def verify(body: VerifyBody) -> dict[str, Any]:
        return run(lambda: svc.verify_code(body.email, body.code))

    @app.post("/v1/auth/logout")
    def logout(authorization: Annotated[str | None, Header()] = None) -> dict[str, str]:
        if authorization and authorization.startswith("Bearer "):
            token = authorization.removeprefix("Bearer ").strip()
            run(lambda: svc.store.logout(token))
        return {"status": "SIGNED_OUT"}

    if settings.mailbox == "local" and settings.environment == "demo":

        @app.post("/v1/dev/mailbox")
        def mailbox(body: MailboxBody) -> dict[str, Any]:
            """Demo-only inbox (refused outside environment=demo by Settings.validate). Shows a
            message only with the ticket returned by the request that produced it. The ticket
            travels in the body, never the URL, so no access log, proxy or CDN log records it."""
            msg = run(lambda: svc.store.mailbox_latest(body.email, body.ticket)) if body.ticket else None
            return {"message": msg, "warning": "demo mailbox"}

    # -- Practice account ------------------------------------------------------------------------
    @app.post("/v1/practice/sample")
    def sample(u: User) -> dict[str, Any]:
        return run(lambda: svc.start_sample(u))

    @app.get("/v1/portfolio")
    def portfolio(u: User) -> dict[str, Any]:
        return run(lambda: svc.portfolio(u))

    @app.get("/v1/scan")
    def scan(u: User) -> dict[str, Any]:
        return run(lambda: svc.scan(u))

    @app.post("/v1/ask")
    def ask(body: AskBody, u: User) -> dict[str, Any]:
        return run(lambda: svc.ask(u, body.message))

    @app.get("/v1/ask/tools")
    def ask_tools(u: User) -> dict[str, Any]:
        return run(svc.ask_tools)

    @app.get("/v1/receipts/{receipt_id}")
    def receipt(receipt_id: str, u: User) -> dict[str, Any]:
        return run(lambda: svc.receipt(u, receipt_id))

    @app.post("/v1/practice/run")
    def practice_run(body: RunBody, u: User) -> dict[str, Any]:
        return run(lambda: svc.practice_run(u, body.run_id, body.confirm))

    @app.post("/v1/rules/consent")
    def consent(body: ConsentBody, u: User) -> dict[str, Any]:
        return run(lambda: svc.consent(u, body.draft_id, body.approval, body.confirm))

    @app.post("/v1/rules/{rule_id}/revoke")
    def revoke(rule_id: str, u: User) -> dict[str, Any]:
        return run(lambda: svc.revoke(u, rule_id))

    @app.post("/v1/rules/{rule_id}/evaluate")
    def evaluate(rule_id: str, u: User) -> dict[str, Any]:
        return run(lambda: svc.evaluate(u, rule_id))

    @app.get("/v1/proposals")
    def proposals(u: User) -> dict[str, Any]:
        return run(lambda: svc.proposals(u))

    @app.post("/v1/proposals/{decision_id}/approve")
    def approve(decision_id: str, body: ApproveBody, u: User) -> dict[str, Any]:
        return run(lambda: svc.approve(u, decision_id, body.confirm, body.sheet_digest))

    @app.post("/v1/practice/advance")
    def advance(body: AdvanceBody, u: User) -> dict[str, Any]:
        return run(lambda: svc.advance(u, body.sessions))

    @app.post("/v1/account/pause")
    def pause(u: User) -> dict[str, Any]:
        return run(lambda: svc.pause(u))

    @app.post("/v1/account/resume")
    def resume(u: User) -> dict[str, Any]:
        return run(lambda: svc.resume(u))

    @app.get("/v1/orders")
    def orders(u: User) -> dict[str, Any]:
        return run(lambda: svc.orders(u))

    @app.post("/v1/orders/{order_id}/cancel")
    def cancel(order_id: str, u: User) -> dict[str, Any]:
        return run(lambda: svc.cancel(u, order_id))

    @app.get("/v1/journal")
    def journal(u: User) -> dict[str, Any]:
        return run(lambda: svc.journal(u))

    @app.get("/v1/decisions/{decision_id}")
    def decision(decision_id: str, u: User) -> dict[str, Any]:
        return run(lambda: svc.explain(u, decision_id))

    # -- E3: forecasts, background engine --------------------------------------------------------
    @app.get("/v1/forecasts")
    def forecasts(u: User, horizon: int | None = None) -> dict[str, Any]:
        return run(lambda: svc.forecast_view(u, horizon))

    @app.get("/v1/forecasts/{forecast_id}")
    def forecast(forecast_id: str, u: User) -> dict[str, Any]:
        return run(lambda: svc.forecast_detail(u, forecast_id))

    @app.get("/v1/system/status")
    def system_status(u: User) -> dict[str, Any]:
        return run(lambda: svc.system_status(u))

    @app.post("/v1/practice/autoplay")
    def autoplay(body: AutoplayBody, u: User) -> dict[str, Any]:
        return run(lambda: svc.set_autoplay(u, body.enabled, body.interval_seconds))

    # The built web client, served last so every /v1 route above takes precedence.
    if settings.web_dir is not None:
        app.mount("/", StaticFiles(directory=settings.web_dir, html=True, check_dir=True), name="web")

    return app

