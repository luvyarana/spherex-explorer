"""HTTP readiness checks using injected dependency probes."""

import runpy
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient

create_app = runpy.run_path(str(Path(__file__).resolve().parents[1] / "services/api/main.py"))[
    "create_app"
]


async def healthy():
    return True


async def failing():
    raise RuntimeError("secret-database-password")


def test_unconfigured_service_is_not_ready():
    with TestClient(create_app()) as client:
        assert client.get("/health").status_code == 200
        response = client.get("/v1/health")
        assert response.status_code == 503
        assert set(response.json()["components"].values()) == {"not_configured"}


def test_service_ready_only_when_all_dependencies_are_ready():
    with TestClient(
        create_app(dict.fromkeys(("postgresql", "redis", "worker"), healthy))
    ) as client:
        assert client.get("/v1/health").status_code == 200
        assert client.get("/v1/health").json()["status"] == "ready"
        assert "/v1/health" in client.get("/openapi.json").json()["paths"]


def test_probe_failure_is_unavailable_without_leaking_exception():
    with TestClient(
        create_app({"postgresql": failing, "redis": healthy, "worker": healthy})
    ) as client:
        response = client.get("/v1/health")
        assert response.status_code == 503
        assert response.json()["components"]["postgresql"] == "unavailable"
        assert "secret" not in response.text
