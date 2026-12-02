"""
SPHEREx Explorer — FastAPI Application Entry Point

The application currently exposes a single /health endpoint.
"""

from fastapi import FastAPI
from fastapi.responses import JSONResponse

app = FastAPI(
    title="SPHEREx Explorer API",
    description=(
        "REST API scaffold for the SPHEREx Explorer scientific research platform. "
        "Planned features include retrieval and analysis of NASA SPHEREx FITS observations, "
        "source detection, cross-epoch comparison, and candidate motion tracking."
    ),
    version="0.1.0",
)


@app.get("/health", tags=["Health"], deprecated=True)
async def health_check() -> dict:
    """Return API process health; dependency readiness is not yet implemented."""
    return {"status": "ok", "service": "spherex-explorer-api"}


@app.get(
    "/v1/health", tags=["Health"], responses={503: {"description": "Dependencies unavailable"}}
)
async def readiness_check() -> JSONResponse:
    """Fail closed until PostgreSQL, Redis and worker heartbeat checks are wired."""
    return JSONResponse(
        status_code=503,
        content={
            "status": "unavailable",
            "components": dict.fromkeys(("postgresql", "redis", "worker"), "not_configured"),
        },
    )
