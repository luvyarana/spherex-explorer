"""Versioned HTTP service with bounded dependency readiness checks."""

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from typing import Annotated, Protocol
from uuid import UUID

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import JSONResponse

from services.api.contracts import AcceptedJob, ComparisonRequest, MeasurementRequest

COMPONENTS = ("postgresql", "redis", "worker")
Probe = Callable[[], Awaitable[bool]]


class SubmissionService(Protocol):
    """Authorize requests and return a job UUID only after transaction commit.

    Implementations must reject missing/invalid credentials with 401 and
    insufficient scope with 403 before writing. Science incompatibility is
    409. This seam does not dispatch workers or implement database writes.
    """

    async def submit(
        self,
        kind: str,
        payload: ComparisonRequest | MeasurementRequest,
        authorization: str | None,
    ) -> UUID: ...


def create_app(
    probes: Mapping[str, Probe] | None = None,
    *,
    submissions: SubmissionService | None = None,
) -> FastAPI:
    """Build an API; probes verify connectivity and a recent worker heartbeat."""
    checks = dict(probes or {})
    if set(checks) - set(COMPONENTS):
        raise ValueError("Unknown readiness component.")
    app = FastAPI(title="SPHEREx Explorer API", version="0.1.0")

    async def submit(kind, payload, authorization):
        if submissions is None:
            raise HTTPException(503, detail={"code": "SUBMISSION_UNAVAILABLE"})
        job_id = await submissions.submit(kind, payload, authorization)
        return AcceptedJob(job_id=job_id, status_url=f"/v1/jobs/{job_id}")

    @app.post("/v1/comparisons", status_code=202, response_model=AcceptedJob)
    async def comparison(
        payload: ComparisonRequest,
        authorization: Annotated[str | None, Header()] = None,
    ) -> AcceptedJob:
        return await submit("comparison", payload, authorization)

    @app.post("/v1/measurements", status_code=202, response_model=AcceptedJob)
    async def measurement(
        payload: MeasurementRequest,
        authorization: Annotated[str | None, Header()] = None,
    ) -> AcceptedJob:
        return await submit("measurement", payload, authorization)

    @app.get("/health", tags=["Health"], deprecated=True)
    async def health_check() -> dict:
        """Legacy process health; use /v1/health for dependency readiness."""
        return {"status": "ok", "service": "spherex-explorer-api"}

    async def check_component(name: str) -> tuple[str, str]:
        if name not in checks:
            return name, "not_configured"
        try:
            ready = await asyncio.wait_for(checks[name](), timeout=2.0)
            return name, "ready" if ready is True else "unavailable"
        except Exception:
            # Do not expose database URLs, credentials or infrastructure errors.
            return name, "unavailable"

    @app.get(
        "/v1/health", tags=["Health"], responses={503: {"description": "Dependencies unavailable"}}
    )
    async def readiness_check() -> JSONResponse:
        states = dict(await asyncio.gather(*(check_component(name) for name in COMPONENTS)))
        ready = all(state == "ready" for state in states.values())
        return JSONResponse(
            status_code=200 if ready else 503,
            content={"status": "ready" if ready else "unavailable", "components": states},
        )

    return app


app = create_app()
