import asyncio
from typing import Any

import pytest

from app.modules.auth import email as email_service


class FakeResponse:
    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict[str, Any]:
        return {"messageId": "<test-message-id>"}


class FakeClient:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def __aenter__(self) -> "FakeClient":
        return self

    async def __aexit__(self, *args: object) -> None:
        return None

    async def post(self, url: str, json: dict[str, Any], headers: dict[str, str]) -> FakeResponse:
        self.calls.append({"url": url, "json": json, "headers": headers})
        return FakeResponse()


def test_send_verification_email_posts_to_brevo(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = FakeClient()
    monkeypatch.setattr(email_service.httpx, "AsyncClient", lambda **kwargs: client)
    monkeypatch.setattr(email_service.settings, "BREVO_API_KEY", "test-api-key")
    monkeypatch.setattr(email_service.settings, "APP_BASE_URL", "http://localhost:8000")

    asyncio.run(
        email_service.send_verification_email("ada@example.com", "Ada Lovelace", "raw-token")
    )

    assert len(client.calls) == 1
    call = client.calls[0]
    assert call["url"] == "https://api.brevo.com/v3/smtp/email"
    assert call["headers"]["api-key"] == "test-api-key"
    assert call["json"]["to"] == [{"email": "ada@example.com", "name": "Ada Lovelace"}]
    assert (
        "http://localhost:8000/api/v1/auth/verify-email?token=raw-token"
        in call["json"]["htmlContent"]
    )


def test_verification_template_renders_link_and_escapes_name() -> None:
    html = email_service.render_email_template(
        "verification.html",
        full_name="<Ada>",
        verification_url="http://localhost:8000/verify?token=abc",
        expires_in_hours=24,
        sender_name="Funded",
    )

    assert 'href="http://localhost:8000/verify?token=abc"' in html
    assert "&lt;Ada&gt;" in html
    assert "<Ada>" not in html


def test_send_verification_email_skips_without_api_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = FakeClient()
    monkeypatch.setattr(email_service.httpx, "AsyncClient", lambda **kwargs: client)
    monkeypatch.setattr(email_service.settings, "BREVO_API_KEY", None)

    asyncio.run(
        email_service.send_verification_email("ada@example.com", "Ada Lovelace", "raw-token")
    )

    assert client.calls == []
