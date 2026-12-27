"""A foreign domain that resolves to this computer must not reach the API."""

import pytest
from fastapi.testclient import TestClient

from app import asgi
from app.config import config


@pytest.fixture(autouse=True)
def settings(monkeypatch):
    monkeypatch.setitem(config.app, "api_key", "")
    monkeypatch.setitem(config.app, "allowed_hosts", [])
    monkeypatch.setitem(config.app, "endpoint", "")
    monkeypatch.delenv("MPT_ALLOWED_HOSTS", raising=False)


def _status(host, **headers):
    return TestClient(asgi.app).get("/ping", headers={"Host": host, **headers}).status_code


@pytest.mark.parametrize(
    "host",
    ["127.0.0.1:8080", "[::1]:8080", "192.168.1.5", "localhost:8080", "api:8080",
     "mac.local", "host.docker.internal:8080"],
)
def test_names_that_public_dns_cannot_serve_are_allowed(host):
    assert _status(host) == 200


@pytest.mark.parametrize(
    "host", ["evil.example:8080", "evil.example.", "127.0.0.1.evil.example", "[::1", "evil.localhost.example"]
)
def test_unknown_domain_is_refused_with_and_without_origin(host):
    assert _status(host) == 403
    assert _status(host, Origin=f"http://{host}") == 403


def test_configured_names_are_allowed(monkeypatch):
    monkeypatch.setitem(config.app, "allowed_hosts", ["One.example"])
    monkeypatch.setenv("MPT_ALLOWED_HOSTS", "two.example, three.example")
    monkeypatch.setitem(config.app, "endpoint", "https://four.example/base")
    for name in ("one", "two", "three", "four"):
        assert _status(f"{name}.example") == 200
    assert _status("five.example") == 403


def test_api_key_replaces_the_host_check(monkeypatch):
    monkeypatch.setitem(config.app, "api_key", "secret")
    assert _status("public.example") == 200
    response = TestClient(asgi.app).get("/api/v1/tasks", headers={"Host": "public.example"})
    assert response.status_code == 401
