import logging
from functools import lru_cache
from pathlib import Path
from typing import Any

import httpx
from jinja2 import Environment, FileSystemLoader, select_autoescape

from app.core.config import settings

logger = logging.getLogger(__name__)

BREVO_SMTP_EMAIL_URL = "https://api.brevo.com/v3/smtp/email"
TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"


@lru_cache(maxsize=1)
def _template_environment() -> Environment:
    return Environment(
        loader=FileSystemLoader(TEMPLATES_DIR),
        autoescape=select_autoescape(enabled_extensions=("html", "xml")),
        trim_blocks=True,
        lstrip_blocks=True,
    )


def render_email_template(template_name: str, **context: Any) -> str:
    template = _template_environment().get_template(template_name)
    return template.render(**context)


def build_verification_url(raw_token: str) -> str:
    base_url = settings.APP_BASE_URL.rstrip("/")
    return f"{base_url}/api/v1/auth/verify-email?token={raw_token}"


def build_password_reset_url(raw_token: str) -> str:
    base_url = settings.FRONTEND_BASE_URL.rstrip("/")
    return f"{base_url}/reset-password?token={raw_token}"


async def _send_email(
    to_email: str,
    full_name: str,
    *,
    subject: str,
    html_content: str,
    description: str,
) -> None:
    if not settings.BREVO_API_KEY:
        logger.warning(
            "BREVO_API_KEY is not configured; skipping %s to %s",
            description,
            to_email,
        )
        return

    payload = {
        "sender": {
            "name": settings.BREVO_SENDER_NAME,
            "email": settings.BREVO_SENDER_EMAIL,
        },
        "to": [{"email": to_email, "name": full_name}],
        "subject": subject,
        "htmlContent": html_content,
    }
    headers = {
        "accept": "application/json",
        "api-key": settings.BREVO_API_KEY,
        "content-type": "application/json",
    }

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.post(BREVO_SMTP_EMAIL_URL, json=payload, headers=headers)
        response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        logger.error(
            "Brevo rejected %s to %s: status=%s body=%s",
            description,
            to_email,
            exc.response.status_code,
            exc.response.text[:1000],
        )
        return
    except httpx.HTTPError:
        logger.exception("Failed to send %s to %s", description, to_email)
        return

    message_id: str | None = None
    try:
        body = response.json()
    except ValueError:
        body = None
    if isinstance(body, dict):
        message_id = body.get("messageId")
    logger.info(
        "%s accepted by Brevo for %s (messageId=%s)",
        description,
        to_email,
        message_id,
    )


async def send_verification_email(to_email: str, full_name: str, raw_token: str) -> None:
    """Send an email-verification link through the Brevo transactional email API."""
    template_context = {
        "full_name": full_name,
        "verification_url": build_verification_url(raw_token),
        "expires_in_hours": settings.EMAIL_VERIFICATION_TOKEN_TTL_HOURS,
        "sender_name": settings.BREVO_SENDER_NAME,
    }
    await _send_email(
        to_email,
        full_name,
        subject="Verify your email address",
        html_content=render_email_template("verification.html", **template_context),
        description="verification email",
    )


async def send_password_reset_email(to_email: str, full_name: str, raw_token: str) -> None:
    """Send a password-reset link through the Brevo transactional email API."""
    template_context = {
        "full_name": full_name,
        "reset_url": build_password_reset_url(raw_token),
        "expires_in_minutes": settings.PASSWORD_RESET_TOKEN_TTL_MINUTES,
        "sender_name": settings.BREVO_SENDER_NAME,
    }
    await _send_email(
        to_email,
        full_name,
        subject="Reset your password",
        html_content=render_email_template("password_reset.html", **template_context),
        description="password reset email",
    )
