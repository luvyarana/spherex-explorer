"""
SPHEREx Explorer — FastAPI Application Entry Point

This module initialises the FastAPI application and registers all API routers.
Only a /health endpoint is defined here until the full API layer is implemented.
"""

from fastapi import FastAPI

app = FastAPI(
    title="SPHEREx Explorer API",
    description=(
        "REST API for the SPHEREx Explorer scientific research platform. "
        "Supports retrieval and analysis of NASA SPHEREx FITS observations, "
        "source detection, cross-epoch comparison, and candidate motion tracking."
    ),
    version="0.1.0",
)


@app.get("/health", tags=["Health"])
async def health_check() -> dict:
    """Return service health status."""
    return {"status": "ok", "service": "spherex-explorer-api"}
