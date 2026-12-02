"""
SPHEREx Explorer — FastAPI Application Entry Point

The application currently exposes a single /health endpoint.
"""

from fastapi import FastAPI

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
@app.get("/v1/health", tags=["Health"])
async def health_check() -> dict:
    """Return API process health; dependency readiness is not yet implemented."""
    return {"status": "ok", "service": "spherex-explorer-api"}
