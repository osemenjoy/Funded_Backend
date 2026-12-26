import hashlib
import secrets
import uuid
from datetime import datetime

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from app.core.config import settings
from app.core.exceptions import InvalidAccessTokenError
from app.core.time import utcnow

# argon2-cffi's PasswordHasher defaults to Type.ID, i.e. Argon2id.
_password_hasher = PasswordHasher()

# Precomputed hash used to equalise login timing when the email is unknown.
_DUMMY_PASSWORD_HASH = _password_hasher.hash("dummy-password-for-timing")


def hash_password(password: str) -> str:
    return _password_hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return _password_hasher.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def verify_dummy_password(password: str) -> None:
    """Burn the same Argon2 work as a real password check, discarding the result."""
    verify_password(password, _DUMMY_PASSWORD_HASH)


def generate_email_token() -> str:
    """Generate a cryptographically secure, URL-safe verification token."""
    return secrets.token_urlsafe(32)


def generate_refresh_token() -> str:
    """Generate a cryptographically secure, opaque refresh token."""
    return secrets.token_urlsafe(48)


def hash_token(token: str) -> str:
    """Hash a raw token for storage. Tokens are high-entropy, so SHA-256 is enough."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_access_token(subject: uuid.UUID, expires_at: datetime) -> str:
    now = utcnow()
    payload = {
        "sub": str(subject),
        "type": "access",
        "iat": int(now.timestamp()),
        "exp": int(expires_at.timestamp()),
        "iss": settings.JWT_ISSUER,
    }
    return jwt.encode(payload, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def decode_access_token(token: str) -> uuid.UUID:
    try:
        payload = jwt.decode(
            token,
            settings.JWT_SECRET_KEY,
            algorithms=[settings.JWT_ALGORITHM],
            issuer=settings.JWT_ISSUER,
            options={"require": ["sub", "type", "iat", "exp", "iss"]},
        )
    except jwt.InvalidTokenError as exc:
        raise InvalidAccessTokenError from exc

    if payload.get("type") != "access":
        raise InvalidAccessTokenError

    subject = payload.get("sub")
    try:
        return uuid.UUID(subject)
    except (TypeError, ValueError) as exc:
        raise InvalidAccessTokenError from exc
