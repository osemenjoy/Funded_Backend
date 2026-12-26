import uuid
from datetime import datetime

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.modules.auth.models import EmailToken, RefreshToken, User


def get_user_by_email(db: Session, email: str) -> User | None:
    return db.scalar(select(User).where(User.email == email))


def get_user_by_id(db: Session, user_id: uuid.UUID) -> User | None:
    return db.get(User, user_id)


def get_email_token(db: Session, token_hash: str, purpose: str) -> EmailToken | None:
    return db.scalar(
        select(EmailToken).where(
            EmailToken.token_hash == token_hash,
            EmailToken.purpose == purpose,
            EmailToken.used_at.is_(None),
        )
    )


def get_refresh_token(
    db: Session, token_hash: str, *, for_update: bool = False
) -> RefreshToken | None:
    statement = select(RefreshToken).where(RefreshToken.token_hash == token_hash)
    if for_update:
        statement = statement.with_for_update()
    return db.scalar(statement)


def add_user(db: Session, user: User) -> None:
    db.add(user)


def add_email_token(db: Session, token: EmailToken) -> None:
    db.add(token)


def add_refresh_token(db: Session, token: RefreshToken) -> None:
    db.add(token)


def invalidate_email_tokens(
    db: Session, *, user_id: uuid.UUID, purpose: str, used_at: datetime
) -> None:
    db.execute(
        update(EmailToken)
        .where(
            EmailToken.user_id == user_id,
            EmailToken.purpose == purpose,
            EmailToken.used_at.is_(None),
        )
        .values(used_at=used_at)
    )


def revoke_refresh_tokens(db: Session, *, user_id: uuid.UUID, revoked_at: datetime) -> None:
    db.execute(
        update(RefreshToken)
        .where(
            RefreshToken.user_id == user_id,
            RefreshToken.revoked_at.is_(None),
        )
        .values(revoked_at=revoked_at)
    )


def revoke_refresh_token_family(db: Session, *, family_id: uuid.UUID, revoked_at: datetime) -> None:
    db.execute(
        update(RefreshToken)
        .where(
            RefreshToken.family_id == family_id,
            RefreshToken.revoked_at.is_(None),
        )
        .values(revoked_at=revoked_at)
    )


def delete_expired_tokens(db: Session, *, cutoff: datetime) -> None:
    """Delete refresh and email tokens whose expiry is older than the cutoff.

    Only rows past their expiry are removed. Revoked refresh tokens are kept
    until they expire because replay detection relies on finding them.
    """
    db.execute(delete(RefreshToken).where(RefreshToken.expires_at < cutoff))
    db.execute(delete(EmailToken).where(EmailToken.expires_at < cutoff))


def flush(db: Session) -> None:
    db.flush()


def commit(db: Session) -> None:
    db.commit()


def rollback(db: Session) -> None:
    db.rollback()
