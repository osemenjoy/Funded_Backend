from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID, uuid4

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.exceptions import (
    AccountInactiveError,
    EmailAlreadyRegisteredError,
    EmailNotVerifiedError,
    InvalidCredentialsError,
    InvalidEmailTokenError,
    InvalidPasswordResetTokenError,
    InvalidRefreshTokenError,
)
from app.core.security import (
    create_access_token,
    generate_email_token,
    generate_refresh_token,
    hash_password,
    hash_token,
    verify_dummy_password,
    verify_password,
)
from app.core.time import as_utc, utcnow
from app.modules.auth import repository
from app.modules.auth.models import (
    EMAIL_VERIFICATION_PURPOSE,
    PASSWORD_RESET_PURPOSE,
    EmailToken,
    RefreshToken,
    User,
)


@dataclass(frozen=True)
class IssuedTokens:
    access_token: str
    refresh_token: str
    expires_in: int
    refresh_expires_in: int


def _normalize_email(email: str) -> str:
    return email.strip().lower()


def get_active_user(db: Session, user_id: UUID) -> User | None:
    user = repository.get_user_by_id(db, user_id)
    if user is None or not user.is_active:
        return None
    return user


def _issue_tokens(
    db: Session,
    user: User,
    *,
    family_id: UUID,
    revoke: RefreshToken | None = None,
) -> IssuedTokens:
    now = utcnow()
    access_expires_at = now + timedelta(minutes=settings.JWT_ACCESS_TOKEN_EXPIRE_MINUTES)
    refresh_expires_at = now + timedelta(days=settings.JWT_REFRESH_TOKEN_EXPIRE_DAYS)
    raw_refresh_token = generate_refresh_token()

    if revoke is not None:
        revoke.revoked_at = now

    repository.add_refresh_token(
        db,
        RefreshToken(
            user_id=user.id,
            family_id=family_id,
            token_hash=hash_token(raw_refresh_token),
            expires_at=refresh_expires_at,
        ),
    )
    repository.commit(db)

    return IssuedTokens(
        access_token=create_access_token(user.id, access_expires_at),
        refresh_token=raw_refresh_token,
        expires_in=int((access_expires_at - now).total_seconds()),
        refresh_expires_in=int((refresh_expires_at - now).total_seconds()),
    )


def register_user(db: Session, full_name: str, email: str, password: str) -> tuple[User, str]:
    """Create an unverified user and a hashed email-verification token.

    Returns the user and the raw token, which is only ever sent by email.
    """
    normalized_email = _normalize_email(email)

    if repository.get_user_by_email(db, normalized_email) is not None:
        raise EmailAlreadyRegisteredError

    user = User(
        full_name=full_name.strip(),
        email=normalized_email,
        password_hash=hash_password(password),
        is_email_verified=False,
    )
    repository.add_user(db, user)
    try:
        repository.flush(db)
    except IntegrityError:
        repository.rollback(db)
        raise EmailAlreadyRegisteredError from None

    raw_token = generate_email_token()
    repository.add_email_token(
        db,
        EmailToken(
            user_id=user.id,
            token_hash=hash_token(raw_token),
            expires_at=utcnow() + timedelta(hours=settings.EMAIL_VERIFICATION_TOKEN_TTL_HOURS),
            purpose=EMAIL_VERIFICATION_PURPOSE,
        ),
    )
    repository.commit(db)
    return user, raw_token


def verify_email_token(db: Session, raw_token: str) -> User:
    """Mark the token as used and the owning user's email as verified."""
    token = repository.get_email_token(db, hash_token(raw_token), EMAIL_VERIFICATION_PURPOSE)
    if token is None:
        raise InvalidEmailTokenError

    now = utcnow()
    if as_utc(token.expires_at) <= now:
        raise InvalidEmailTokenError

    user = repository.get_user_by_id(db, token.user_id)
    if user is None:
        raise InvalidEmailTokenError

    user.is_email_verified = True
    token.used_at = now
    repository.commit(db)
    return user


def authenticate_user(db: Session, email: str, password: str) -> User:
    user = repository.get_user_by_email(db, _normalize_email(email))
    if user is None:
        # Run the same expensive Argon2 verification as a real check so response
        # time does not reveal whether the email exists.
        verify_dummy_password(password)
        raise InvalidCredentialsError
    if not verify_password(password, user.password_hash):
        raise InvalidCredentialsError
    if not user.is_active:
        raise AccountInactiveError
    if not user.is_email_verified:
        raise EmailNotVerifiedError
    return user


def login_user(db: Session, email: str, password: str) -> IssuedTokens:
    user = authenticate_user(db, email, password)
    return _issue_tokens(db, user, family_id=uuid4())


def rotate_refresh_token(db: Session, raw_refresh_token: str) -> IssuedTokens:
    """Validate a refresh token, revoke it, and issue a new token pair."""
    token = repository.get_refresh_token(db, hash_token(raw_refresh_token), for_update=True)
    if token is None:
        raise InvalidRefreshTokenError

    now = utcnow()
    if token.revoked_at is not None:
        # A revoked token being presented again means it was replayed (likely
        # stolen). Revoke every active token in the same family and persist
        # that revocation before raising, so the 401 does not undo it.
        repository.revoke_refresh_token_family(db, family_id=token.family_id, revoked_at=now)
        repository.commit(db)
        raise InvalidRefreshTokenError

    if as_utc(token.expires_at) <= now:
        raise InvalidRefreshTokenError

    user = repository.get_user_by_id(db, token.user_id)
    if user is None or not user.is_active:
        raise InvalidRefreshTokenError

    return _issue_tokens(db, user, family_id=token.family_id, revoke=token)


def revoke_refresh_token(db: Session, raw_refresh_token: str) -> bool:
    """Revoke an active refresh token. Returns False when it was already inactive."""
    token = repository.get_refresh_token(db, hash_token(raw_refresh_token))
    if token is None or token.revoked_at is not None:
        return False

    token.revoked_at = utcnow()
    repository.commit(db)
    return True


def resend_verification(db: Session, email: str) -> tuple[User, str] | None:
    """Invalidate outstanding verification tokens and issue a new one.

    Returns None when the account does not exist, is inactive, or is already
    verified so callers can respond without revealing account state.
    """
    user = repository.get_user_by_email(db, _normalize_email(email))
    if user is None or not user.is_active or user.is_email_verified:
        return None

    now = utcnow()
    repository.invalidate_email_tokens(
        db,
        user_id=user.id,
        purpose=EMAIL_VERIFICATION_PURPOSE,
        used_at=now,
    )

    raw_token = generate_email_token()
    repository.add_email_token(
        db,
        EmailToken(
            user_id=user.id,
            token_hash=hash_token(raw_token),
            expires_at=now + timedelta(hours=settings.EMAIL_VERIFICATION_TOKEN_TTL_HOURS),
            purpose=EMAIL_VERIFICATION_PURPOSE,
        ),
    )
    repository.commit(db)
    return user, raw_token


def create_password_reset_token(db: Session, email: str) -> tuple[User, str] | None:
    """Invalidate outstanding reset tokens and issue a new one.

    Returns None when the account does not exist or is inactive so callers can
    respond without revealing account state.
    """
    user = repository.get_user_by_email(db, _normalize_email(email))
    if user is None or not user.is_active:
        return None

    now = utcnow()
    repository.invalidate_email_tokens(
        db,
        user_id=user.id,
        purpose=PASSWORD_RESET_PURPOSE,
        used_at=now,
    )

    raw_token = generate_email_token()
    repository.add_email_token(
        db,
        EmailToken(
            user_id=user.id,
            token_hash=hash_token(raw_token),
            expires_at=now + timedelta(minutes=settings.PASSWORD_RESET_TOKEN_TTL_MINUTES),
            purpose=PASSWORD_RESET_PURPOSE,
        ),
    )
    repository.commit(db)
    return user, raw_token


# TODO(M6): schedule cleanup_expired_tokens with Celery once the worker exists.
def cleanup_expired_tokens(db: Session, *, retention_days: int | None = None) -> None:
    """Delete tokens that expired more than the retention window ago."""
    days = settings.TOKEN_CLEANUP_RETENTION_DAYS if retention_days is None else retention_days
    cutoff = utcnow() - timedelta(days=days)
    repository.delete_expired_tokens(db, cutoff=cutoff)
    repository.commit(db)


def reset_password(db: Session, raw_token: str, new_password: str) -> User:
    """Set a new password, consume the token, and revoke active refresh tokens."""
    token = repository.get_email_token(db, hash_token(raw_token), PASSWORD_RESET_PURPOSE)
    if token is None:
        raise InvalidPasswordResetTokenError

    now = utcnow()
    if as_utc(token.expires_at) <= now:
        raise InvalidPasswordResetTokenError

    user = repository.get_user_by_id(db, token.user_id)
    if user is None or not user.is_active:
        raise InvalidPasswordResetTokenError

    user.password_hash = hash_password(new_password)
    repository.invalidate_email_tokens(
        db,
        user_id=user.id,
        purpose=PASSWORD_RESET_PURPOSE,
        used_at=now,
    )
    repository.revoke_refresh_tokens(db, user_id=user.id, revoked_at=now)
    repository.commit(db)
    return user
