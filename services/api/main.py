"""Versioned HTTP service with bounded dependency readiness checks."""

import asyncio
from collections.abc import Awaitable, Callable, Mapping

from fastapi import FastAPI
from fastapi.responses import JSONResponse

COMPONENTS = ("postgresql", "redis", "worker")
Probe = Callable[[], Awaitable[bool]]


def create_app(probes: Mapping[str, Probe] | None = None) -> FastAPI:
    """Build an API; probes verify connectivity and a recent worker heartbeat."""
    checks = dict(probes or {})
    if set(checks) - set(COMPONENTS):
        raise ValueError("Unknown readiness component.")
    app = FastAPI(title="SPHEREx Explorer API", version="0.1.0")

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
