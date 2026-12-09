import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.security_headers import SecurityHeadersMiddleware


@pytest.fixture
def app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(SecurityHeadersMiddleware)

    @app.get("/test")
    async def test_endpoint():
        return {"ok": True}

    return app


def test_security_headers_present(app: FastAPI):
    """Every response includes the 3 mandatory security headers."""
    with TestClient(app) as client:
        response = client.get("/test")

    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert "default-src 'self'" in response.headers["content-security-policy"]
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]


def test_csp_allows_swagger_cdn(app: FastAPI):
    """CSP must allow cdn.jsdelivr.net for Swagger UI to work in dev."""
    with TestClient(app) as client:
        response = client.get("/docs")
    csp = response.headers["content-security-policy"]
    assert (
        "https://cdn.jsdelivr.net" in csp
    ), f"Swagger CDN not in CSP — /docs will be broken. CSP was: {csp}"


def test_strict_csp_on_api_endpoints(app: FastAPI):
    """API endpoints get the strict CSP — no external CDN allowed."""
    with TestClient(app) as client:
        response = client.get("/test")
    csp = response.headers["content-security-policy"]
    assert (
        "cdn.jsdelivr.net" not in csp
    ), f"API endpoints should NOT allow external CDN — strict CSP only. CSP was: {csp}"
    assert (
        "'unsafe-inline'" not in csp.split("script-src")[1].split(";")[0]
    ), "API endpoints should NOT allow inline scripts in script-src"


def test_hsts_not_added_on_http(app: FastAPI):
    """HSTS must NOT be added on plain HTTP — would break local dev."""
    with TestClient(app) as client:
        response = client.get("/test")
    assert "strict-transport-security" not in response.headers


def test_hsts_added_when_proxied_https(app: FastAPI):
    """HSTS IS added when X-Forwarded-Proto: https (production behind LB)."""
    with TestClient(app) as client:
        response = client.get("/test", headers={"X-Forwarded-Proto": "https"})
    assert "strict-transport-security" in response.headers
    assert "max-age=31536000" in response.headers["strict-transport-security"]


def test_headers_on_error_response(app: FastAPI):
    """Security headers are present even on 404/500 responses."""
    with TestClient(app) as client:
        response = client.get("/nonexistent")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
