"""FastAPI application: beacon ingestion, site management and analytics reads."""

from __future__ import annotations

import time
import uuid
from contextlib import asynccontextmanager
from typing import Annotated, Any, Literal

from fastapi import Depends, FastAPI, Query, Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import ValidationError as PydanticValidationError
from starlette.datastructures import Headers, MutableHeaders

from pulse import __version__
from pulse.analytics.queries import Analytics
from pulse.config import Settings
from pulse.errors import (
    PayloadTooLarge,
    PulseError,
    RateLimited,
    StorageError,
    Unauthorized,
    ValidationError,
)
from pulse.hashing import constant_time_equal
from pulse.ingestion.collector import CollectContext
from pulse.logging import (
    configure_logging,
    get_logger,
    request_id_var,
    site_id_var,
)
from pulse.schemas import (
    CollectPayload,
    ErrorResponse,
    FunnelRequest,
    FunnelResponse,
    HealthResponse,
    SiteCreate,
    SiteListResponse,
    SiteOut,
    SiteUpdate,
    SummaryResponse,
    TimeseriesResponse,
    TopResponse,
)
from pulse.service import PulseService
from pulse.storage import utc_now_ms
from pulse.timeparse import resolve_range

LOGGER = get_logger(__name__)
TOKEN_HEADER = "x-admin-token"
ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    401: {"model": ErrorResponse},
    404: {"model": ErrorResponse},
    413: {"model": ErrorResponse},
    422: {"model": ErrorResponse},
    429: {"model": ErrorResponse},
    503: {"model": ErrorResponse},
}


class CollectCorsMiddleware:
    """Allow any origin to post beacons to /collect, and nothing else."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http" or not str(scope.get("path", "")).startswith("/collect"):
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        origin = headers.get("origin")
        if scope.get("method") == "OPTIONS":
            response = Response(
                status_code=status.HTTP_204_NO_CONTENT,
                headers={
                    "access-control-allow-origin": origin or "*",
                    "access-control-allow-methods": "POST, OPTIONS",
                    "access-control-allow-headers": "content-type",
                    "access-control-max-age": "600",
                    "vary": "Origin",
                },
            )
            await response(scope, receive, send)
            return

        async def send_with_cors(message: dict[str, Any]) -> None:
            if message.get("type") == "http.response.start":
                mutable = MutableHeaders(scope=message)
                mutable["access-control-allow-origin"] = origin or "*"
                mutable["vary"] = "Origin"
            await send(message)

        await self.app(scope, receive, send_with_cors)


def _service(request: Request) -> PulseService:
    service: PulseService | None = getattr(request.app.state, "pulse", None)
    if service is None:
        raise StorageError("The analytics service is not initialized")
    return service


def _analytics(request: Request) -> Analytics:
    analytics = _service(request).analytics
    if analytics is None:
        raise StorageError("The analytics service is not initialized")
    return analytics


def admin_guard(request: Request) -> None:
    """Constant-time admin token check shared by the management API."""
    service = _service(request)
    provided = request.headers.get(TOKEN_HEADER, "")
    if not provided:
        authorization = request.headers.get("authorization", "")
        if authorization.lower().startswith("bearer "):
            provided = authorization[7:].strip()
    expected = service.settings.admin_token
    if not provided or not constant_time_equal(provided, expected):
        raise Unauthorized()


async def _read_body(request: Request, limit: int) -> bytes:
    declared = request.headers.get("content-length")
    if declared:
        try:
            declared_length = int(declared)
        except ValueError as exc:
            raise ValidationError("Content-Length must be an integer") from exc
        if declared_length > limit:
            raise PayloadTooLarge(
                details={"limit_bytes": limit, "declared_bytes": declared_length}
            )
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > limit:
            raise PayloadTooLarge(details={"limit_bytes": limit})
        chunks.append(chunk)
    return b"".join(chunks)


def _client_ip(request: Request, settings: Settings) -> str:
    if settings.trust_proxy_headers:
        forwarded = request.headers.get("x-forwarded-for", "")
        candidate = forwarded.split(",")[0].strip()
        if candidate:
            import ipaddress

            try:
                return str(ipaddress.ip_address(candidate))
            except ValueError:
                LOGGER.warning("invalid_forwarded_for_ignored")
    if request.client and request.client.host:
        return request.client.host
    return "0.0.0.0"


def create_app(settings: Settings | None = None, *, service: PulseService | None = None) -> FastAPI:
    resolved = settings or Settings.from_env()
    configure_logging(resolved.log_level)
    owned = service is None
    pulse = service or PulseService(resolved)

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        if owned or not pulse.started:
            await pulse.start()
        application.state.pulse = pulse
        try:
            yield
        finally:
            if owned:
                await pulse.stop()

    application = FastAPI(
        title="Pulse Analytics API",
        version=__version__,
        summary="Cookieless, GDPR-first web analytics",
        lifespan=lifespan,
        responses=ERROR_RESPONSES,
    )
    application.state.settings = resolved
    application.state.pulse = pulse
    application.add_middleware(CollectCorsMiddleware)
    if resolved.cors_origins:
        application.add_middleware(
            CORSMiddleware,
            allow_origins=list(resolved.cors_origins),
            allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
            allow_headers=["content-type", TOKEN_HEADER, "authorization"],
            max_age=600,
        )

    @application.middleware("http")
    async def request_context(request: Request, call_next: Any) -> Response:
        request_id = request.headers.get("x-request-id") or uuid.uuid4().hex[:16]
        token = request_id_var.set(request_id)
        started = time.perf_counter()
        response: Response | None = None
        failed = False
        try:
            response = await call_next(request)
            response.headers["x-request-id"] = request_id
            return response
        except Exception as exc:
            failed = True
            LOGGER.exception(
                "request_failed",
                extra={
                    "fields": {
                        "method": request.method,
                        "path": request.url.path,
                        "error": type(exc).__name__,
                    }
                },
            )
            raise
        finally:
            LOGGER.info(
                "request_completed",
                extra={
                    "fields": {
                        "method": request.method,
                        "path": request.url.path,
                        "status": response.status_code if response is not None else 500,
                        "failed": failed,
                        "duration_ms": round((time.perf_counter() - started) * 1000, 2),
                    }
                },
            )
            site_id_var.set(None)
            request_id_var.reset(token)

    def _pulse_error_response(exc: PulseError) -> JSONResponse:
        headers = {"x-request-id": request_id_var.get() or ""}
        if isinstance(exc, RateLimited):
            headers["retry-after"] = "5"
        return JSONResponse(
            {"error": exc.to_payload()}, status_code=exc.status_code, headers=headers
        )

    @application.exception_handler(PulseError)
    async def handle_pulse_error(_: Request, exc: PulseError) -> JSONResponse:
        return _pulse_error_response(exc)

    @application.exception_handler(RequestValidationError)
    async def handle_request_validation(
        _: Request, exc: RequestValidationError
    ) -> JSONResponse:
        details = [
            {
                "location": ".".join(str(part) for part in error.get("loc", [])),
                "message": error.get("msg", "invalid value"),
                "type": error.get("type", "value_error"),
            }
            for error in exc.errors()
        ]
        failure = ValidationError("Request validation failed", details={"errors": details})
        return _pulse_error_response(failure)

    @application.exception_handler(Exception)
    async def handle_unexpected(_: Request, exc: Exception) -> JSONResponse:
        LOGGER.exception("unhandled_exception", extra={"fields": {"error": str(exc)}})
        return JSONResponse(
            {"error": {"code": "internal_error", "message": "The request could not be completed."}},
            status_code=500,
        )

    @application.get("/", include_in_schema=False)
    async def root() -> dict[str, str]:
        return {
            "name": "Pulse Analytics",
            "version": __version__,
            "docs": "/docs",
            "health": "/api/health",
        }

    @application.get(
        "/api/health",
        response_model=HealthResponse,
        responses={503: {"model": HealthResponse}},
    )
    async def health(request: Request) -> dict[str, Any] | JSONResponse:
        report = await _service(request).health()
        healthy = report["database"] == "ok"
        payload = {
            "status": "ok" if healthy else "degraded",
            "version": __version__,
            "database": report["database"],
            "queue": report["queue"],
            "worker": report["worker"],
        }
        if not healthy:
            return JSONResponse(status_code=503, content=payload)
        return payload

    @application.post("/collect", status_code=status.HTTP_202_ACCEPTED)
    async def collect(request: Request) -> Response:
        active = _service(request)
        if active.collector is None:
            raise StorageError("Ingestion is not initialized")
        body = await _read_body(request, active.settings.max_payload_bytes)
        if not body:
            raise ValidationError("The request body is empty")
        try:
            import orjson

            document = orjson.loads(body)
        except ImportError:  # pragma: no cover - orjson is a declared dependency
            import json

            try:
                document = json.loads(body)
            except ValueError as exc:
                raise ValidationError("The request body must be valid JSON") from exc
        except ValueError as exc:
            raise ValidationError("The request body must be valid JSON") from exc
        if not isinstance(document, dict):
            raise ValidationError("The request body must be a JSON object")
        try:
            payload = CollectPayload.model_validate(document)
        except PydanticValidationError as exc:
            details = [
                {
                    "location": ".".join(str(part) for part in error.get("loc", [])),
                    "message": error.get("msg", "invalid value"),
                    "type": error.get("type", "value_error"),
                }
                for error in exc.errors()
            ]
            raise ValidationError("Event validation failed", details={"errors": details}) from exc
        context = CollectContext(
            client_ip=_client_ip(request, active.settings),
            user_agent=request.headers.get("user-agent", ""),
            now_ms=utc_now_ms(),
            origin=request.headers.get("origin"),
        )
        outcome = await active.collector.ingest(payload, context)
        if not outcome.accepted:
            return Response(status_code=status.HTTP_204_NO_CONTENT)
        return Response(
            status_code=status.HTTP_202_ACCEPTED,
            headers={"x-event-id": outcome.event_id or ""},
        )

    # -- site management ---------------------------------------------------------

    @application.get(
        "/api/sites",
        response_model=SiteListResponse,
        dependencies=[Depends(admin_guard)],
    )
    async def list_sites(request: Request) -> dict[str, Any]:
        return {"sites": await _service(request).database.list_sites()}

    @application.post(
        "/api/sites",
        response_model=SiteOut,
        status_code=status.HTTP_201_CREATED,
        dependencies=[Depends(admin_guard)],
    )
    async def create_site(payload: SiteCreate, request: Request) -> dict[str, Any]:
        site = await _service(request).database.create_site(
            name=payload.name,
            domain=payload.domain,
            allowed_origins=payload.allowed_origins,
        )
        return site

    @application.get(
        "/api/sites/{site_id}",
        response_model=SiteOut,
        dependencies=[Depends(admin_guard)],
    )
    async def get_site(site_id: str, request: Request) -> dict[str, Any]:
        return await _service(request).database.get_site(site_id)

    @application.patch(
        "/api/sites/{site_id}",
        response_model=SiteOut,
        dependencies=[Depends(admin_guard)],
    )
    async def update_site(
        site_id: str, payload: SiteUpdate, request: Request
    ) -> dict[str, Any]:
        active = _service(request)
        site = await active.database.update_site(
            site_id,
            name=payload.name,
            domain=payload.domain,
            allowed_origins=payload.allowed_origins,
            archived=payload.archived,
        )
        if active.collector is not None:
            active.collector.sites.invalidate()
        return site

    @application.post(
        "/api/sites/{site_id}/rotate-key",
        response_model=SiteOut,
        dependencies=[Depends(admin_guard)],
    )
    async def rotate_site_key(site_id: str, request: Request) -> dict[str, Any]:
        active = _service(request)
        site = await active.database.rotate_site_key(site_id)
        if active.collector is not None:
            active.collector.sites.invalidate()
        return site

    @application.delete(
        "/api/sites/{site_id}",
        status_code=status.HTTP_204_NO_CONTENT,
        dependencies=[Depends(admin_guard)],
    )
    async def delete_site(site_id: str, request: Request) -> Response:
        active = _service(request)
        await active.database.delete_site(site_id)
        if active.collector is not None:
            active.collector.sites.invalidate()
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    # -- analytics ---------------------------------------------------------------

    @application.get(
        "/api/sites/{site_id}/summary",
        response_model=SummaryResponse,
        dependencies=[Depends(admin_guard)],
    )
    async def summary(
        site_id: str,
        request: Request,
        start: str | None = Query(default=None),
        end: str | None = Query(default=None),
    ) -> dict[str, Any]:
        active = _service(request)
        await active.database.get_site(site_id)
        start_ms, end_ms = resolve_range(start, end, now_ms=utc_now_ms())
        return await _analytics(request).summary(site_id, start_ms, end_ms)

    @application.get(
        "/api/sites/{site_id}/timeseries",
        response_model=TimeseriesResponse,
        dependencies=[Depends(admin_guard)],
    )
    async def timeseries(
        site_id: str,
        request: Request,
        start: str | None = Query(default=None),
        end: str | None = Query(default=None),
        interval: Annotated[Literal["hour", "day", "week"], Query()] = "day",
    ) -> dict[str, Any]:
        active = _service(request)
        await active.database.get_site(site_id)
        start_ms, end_ms = resolve_range(start, end, now_ms=utc_now_ms())
        return await _analytics(request).timeseries(site_id, start_ms, end_ms, interval)

    @application.get(
        "/api/sites/{site_id}/top/{dimension}",
        response_model=TopResponse,
        dependencies=[Depends(admin_guard)],
    )
    async def top(
        site_id: str,
        dimension: Literal["pages", "referrers", "events", "browsers"],
        request: Request,
        start: str | None = Query(default=None),
        end: str | None = Query(default=None),
        limit: int = Query(default=10, ge=1, le=100),
    ) -> dict[str, Any]:
        active = _service(request)
        await active.database.get_site(site_id)
        start_ms, end_ms = resolve_range(start, end, now_ms=utc_now_ms())
        analytics = _analytics(request)
        handlers = {
            "pages": analytics.top_pages,
            "referrers": analytics.top_referrers,
            "events": analytics.top_events,
            "browsers": analytics.browsers,
        }
        return await handlers[dimension](site_id, start_ms, end_ms, limit)

    @application.post(
        "/api/sites/{site_id}/funnel",
        response_model=FunnelResponse,
        dependencies=[Depends(admin_guard)],
    )
    async def funnel(
        site_id: str,
        payload: FunnelRequest,
        request: Request,
        start: str | None = Query(default=None),
        end: str | None = Query(default=None),
    ) -> dict[str, Any]:
        active = _service(request)
        await active.database.get_site(site_id)
        start_ms, end_ms = resolve_range(start, end, now_ms=utc_now_ms())
        steps = [step.model_dump() for step in payload.steps]
        return await _analytics(request).funnel(
            site_id,
            start_ms,
            end_ms,
            steps,
            window_minutes=payload.window_minutes,
        )

    return application


app = create_app()
