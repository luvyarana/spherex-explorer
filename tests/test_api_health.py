"""HTTP readiness checks using injected dependency probes."""

import pytest
from fastapi.testclient import TestClient

import services.api.main as api
from services.api.main import create_app


async def healthy():
    return True


async def failing():
    raise RuntimeError("secret-database-password")


async def truthy_but_not_true():
    return 1


def test_unconfigured_service_is_not_ready():
    with TestClient(create_app()) as client:
        assert client.get("/health").status_code == 200
        response = client.get("/v1/health")
        assert response.status_code == 503
        assert set(response.json()["components"].values()) == {"not_configured"}


def test_service_ready_only_when_all_dependencies_are_ready():
    with TestClient(create_app(dict.fromkeys(("postgresql", "worker"), healthy))) as client:
        assert client.get("/v1/health").status_code == 200
        assert client.get("/v1/health").json()["status"] == "ready"
        assert "/v1/health" in client.get("/openapi.json").json()["paths"]


def test_probe_failure_is_unavailable_without_leaking_exception():
    with TestClient(create_app({"postgresql": failing, "worker": healthy})) as client:
        response = client.get("/v1/health")
        assert response.status_code == 503
        assert response.json()["components"]["postgresql"] == "unavailable"
        assert "secret" not in response.text


def test_only_true_counts_as_ready():
    with TestClient(create_app({"postgresql": truthy_but_not_true, "worker": healthy})) as c:
        assert c.get("/v1/health").json()["components"]["postgresql"] == "unavailable"


def test_a_slow_probe_times_out(monkeypatch):
    async def instant_timeout(awaitable, timeout):
        awaitable.close()
        raise TimeoutError

    monkeypatch.setattr(api.asyncio, "wait_for", instant_timeout)
    with TestClient(create_app({"postgresql": healthy, "worker": healthy})) as client:
        assert client.get("/v1/health").status_code == 503


def test_unknown_components_are_refused():
    with pytest.raises(ValueError):
        create_app({"redis": healthy})
