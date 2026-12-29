import re
import uuid

import pytest
from fastapi.testclient import TestClient

from app.main import app


def _admin_routes() -> list[tuple[str, str]]:
    routes: list[tuple[str, str]] = []
    paths = app.openapi()["paths"]
    for path, operations in paths.items():
        if not path.startswith("/api/v1/admin"):
            continue
        for method in operations:
            method_upper = method.upper()
            if method_upper not in {"HEAD", "OPTIONS", "PARAMETERS"}:
                routes.append((method_upper, path))
    return sorted(routes)


def _concrete_path(path: str) -> str:
    return re.sub(r"\{[^}]+\}", str(uuid.uuid4()), path)


@pytest.mark.parametrize(("method", "path"), _admin_routes())
def test_admin_routes_require_admin(
    client: TestClient,
    method: str,
    path: str,
    non_admin_headers: dict[str, str],
) -> None:
    url = _concrete_path(path)
    kwargs: dict[str, object] = {}
    if method in {"POST", "PATCH", "PUT"}:
        kwargs["json"] = {}

    anonymous = client.request(method, url, **kwargs)
    assert anonymous.status_code == 401, (method, path, anonymous.text)

    non_admin = client.request(method, url, headers=non_admin_headers, **kwargs)
    assert non_admin.status_code == 403, (method, path, non_admin.text)


def test_errors_use_standard_envelope(client: TestClient) -> None:
    response = client.get("/api/v1/auth/me")

    assert response.status_code == 401
    body = response.json()
    assert body["error"] == {"code": "unauthorized", "message": "Not authenticated"}
    assert body["detail"] == "Not authenticated"


def test_validation_errors_use_standard_envelope(client: TestClient) -> None:
    response = client.post("/api/v1/auth/register", json={})

    assert response.status_code == 422
    body = response.json()
    assert body["error"]["code"] == "validation_error"
    assert isinstance(body["error"]["details"], list)
