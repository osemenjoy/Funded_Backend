import uuid
from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
import pytest
from fastapi import APIRouter, Depends, FastAPI, HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import settings
from app.core.db import Base, get_db
from app.core.security import (
    create_access_token,
    decode_access_token,
    hash_token,
    verify_password,
)
from app.core.time import utcnow
from app.main import app
from app.modules.auth import router as auth_routes
from app.modules.auth.dependencies import get_current_admin, get_current_user
from app.modules.auth.models import (
    EMAIL_VERIFICATION_PURPOSE,
    PASSWORD_RESET_PURPOSE,
    EmailToken,
    RefreshToken,
    User,
)
from app.modules.auth.service import cleanup_expired_tokens

REGISTER_URL = "/api/v1/auth/register"
ME_URL = "/api/v1/auth/me"
VERIFY_URL = "/api/v1/auth/verify-email"
LOGIN_URL = "/api/v1/auth/login"
REFRESH_URL = "/api/v1/auth/refresh"
LOGOUT_URL = "/api/v1/auth/logout"
RESEND_URL = "/api/v1/auth/resend-verification"
FORGOT_URL = "/api/v1/auth/forgot-password"
RESET_URL = "/api/v1/auth/reset-password"

PASSWORD = "correct-horse-battery"
NEW_PASSWORD = "a-brand-new-password"


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


@pytest.fixture()
def db_session() -> Generator[Session, None, None]:
    engine = create_engine(
        "sqlite+pysqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    testing_session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    db = testing_session()
    try:
        yield db
    finally:
        db.close()
        Base.metadata.drop_all(engine)
        engine.dispose()


@pytest.fixture()
def client(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> Generator[TestClient, None, None]:
    def override_get_db() -> Generator[Session, None, None]:
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    monkeypatch.setattr(settings, "BREVO_API_KEY", None)
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.clear()


@pytest.fixture()
def sent_tokens(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    tokens: list[str] = []

    async def fake_send(to_email: str, full_name: str, raw_token: str) -> None:
        tokens.append(raw_token)

    monkeypatch.setattr(auth_routes, "send_verification_email", fake_send)
    return tokens


@pytest.fixture()
def sent_reset_tokens(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    tokens: list[str] = []

    async def fake_send(to_email: str, full_name: str, raw_token: str) -> None:
        tokens.append(raw_token)

    monkeypatch.setattr(auth_routes, "send_password_reset_email", fake_send)
    return tokens


def _register(
    client: TestClient,
    *,
    email: str = "ada@example.com",
    password: str = PASSWORD,
) -> None:
    response = client.post(
        REGISTER_URL,
        json={
            "full_name": "Ada Lovelace",
            "email": email,
            "password": password,
        },
    )
    assert response.status_code == 201, response.text


def _verify_user(db_session: Session, email: str = "ada@example.com") -> User:
    user = db_session.scalar(select(User).where(User.email == email))
    assert user is not None
    user.is_email_verified = True
    db_session.commit()
    return user


def _login(
    client: TestClient,
    *,
    email: str = "ada@example.com",
    password: str = PASSWORD,
) -> dict[str, Any]:
    response = client.post(LOGIN_URL, json={"email": email, "password": password})
    assert response.status_code == 200, response.text
    data: dict[str, Any] = response.json()
    return data


def test_register_creates_unverified_user_and_hashed_token(
    client: TestClient, db_session: Session, sent_tokens: list[str]
) -> None:
    _register(client)

    user = db_session.scalar(select(User).where(User.email == "ada@example.com"))
    assert user is not None
    assert user.is_email_verified is False
    assert user.password_hash != PASSWORD
    assert verify_password(PASSWORD, user.password_hash)

    token = db_session.scalar(select(EmailToken).where(EmailToken.user_id == user.id))
    assert token is not None
    assert token.purpose == EMAIL_VERIFICATION_PURPOSE
    assert token.used_at is None
    assert token.token_hash == hash_token(sent_tokens[0])
    assert token.token_hash != sent_tokens[0]
    assert _as_utc(token.expires_at) > utcnow()


def test_register_rejects_duplicate_email(client: TestClient, sent_tokens: list[str]) -> None:
    _register(client)

    response = client.post(
        REGISTER_URL,
        json={
            "full_name": "Ada Again",
            "email": "ADA@example.com",
            "password": "another-password",
        },
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "Email already registered"


def test_register_rejects_password_too_short(client: TestClient) -> None:
    response = client.post(
        REGISTER_URL,
        json={
            "full_name": "Ada Lovelace",
            "email": "ada@example.com",
            "password": "x" * 11,
        },
    )

    assert response.status_code == 422


def test_register_rejects_password_too_long(client: TestClient) -> None:
    response = client.post(
        REGISTER_URL,
        json={
            "full_name": "Ada Lovelace",
            "email": "ada@example.com",
            "password": "x" * 129,
        },
    )

    assert response.status_code == 422


def test_register_accepts_valid_password(client: TestClient, sent_tokens: list[str]) -> None:
    response = client.post(
        REGISTER_URL,
        json={
            "full_name": "Ada Lovelace",
            "email": "ada@example.com",
            "password": "x" * 12,
        },
    )

    assert response.status_code == 201


def test_reset_password_enforces_password_policy(
    client: TestClient,
    db_session: Session,
    sent_tokens: list[str],
    sent_reset_tokens: list[str],
) -> None:
    _register(client)
    client.post(FORGOT_URL, json={"email": "ada@example.com"})
    raw_token = sent_reset_tokens[0]

    too_short = client.post(
        RESET_URL,
        json={"token": raw_token, "new_password": "x" * 11},
    )
    assert too_short.status_code == 422

    too_long = client.post(
        RESET_URL,
        json={"token": raw_token, "new_password": "x" * 129},
    )
    assert too_long.status_code == 422

    valid = client.post(
        RESET_URL,
        json={"token": raw_token, "new_password": "x" * 12},
    )
    assert valid.status_code == 200


def test_verify_email_marks_user_verified_and_token_used(
    client: TestClient, db_session: Session, sent_tokens: list[str]
) -> None:
    _register(client)

    response = client.get(VERIFY_URL, params={"token": sent_tokens[0]})

    assert response.status_code == 200
    assert response.json() == {
        "message": "Email verified successfully",
        "email": "ada@example.com",
    }

    db_session.expire_all()
    user = db_session.scalar(select(User).where(User.email == "ada@example.com"))
    assert user is not None
    assert user.is_email_verified is True

    token = db_session.scalar(select(EmailToken).where(EmailToken.user_id == user.id))
    assert token is not None
    assert token.used_at is not None

    reuse = client.get(VERIFY_URL, params={"token": sent_tokens[0]})
    assert reuse.status_code == 400


def test_verify_email_rejects_unknown_token(client: TestClient, db_session: Session) -> None:
    response = client.get(VERIFY_URL, params={"token": "not-a-real-token"})

    assert response.status_code == 400
    user = db_session.scalar(select(User).where(User.email == "ada@example.com"))
    assert user is None


def test_verify_email_rejects_expired_token(
    client: TestClient, db_session: Session, sent_tokens: list[str]
) -> None:
    _register(client)

    token = db_session.scalar(
        select(EmailToken).where(EmailToken.token_hash == hash_token(sent_tokens[0]))
    )
    assert token is not None
    token.expires_at = utcnow() - timedelta(seconds=1)
    db_session.commit()

    response = client.get(VERIFY_URL, params={"token": sent_tokens[0]})

    assert response.status_code == 400
    db_session.expire_all()
    user = db_session.scalar(select(User).where(User.email == "ada@example.com"))
    assert user is not None
    assert user.is_email_verified is False
    token = db_session.scalar(
        select(EmailToken).where(EmailToken.token_hash == hash_token(sent_tokens[0]))
    )
    assert token is not None
    assert token.used_at is None


def test_login_issues_jwt_and_hashed_refresh_token(
    client: TestClient, db_session: Session, sent_tokens: list[str]
) -> None:
    _register(client)
    user = _verify_user(db_session)

    body = _login(client)

    assert body["token_type"] == "bearer"
    assert body["expires_in"] > 0
    assert body["refresh_expires_in"] > 0
    assert decode_access_token(body["access_token"]) == user.id

    db_session.expire_all()
    stored = db_session.scalar(select(RefreshToken).where(RefreshToken.user_id == user.id))
    assert stored is not None
    assert stored.revoked_at is None
    assert stored.token_hash == hash_token(body["refresh_token"])
    assert stored.token_hash != body["refresh_token"]
    assert _as_utc(stored.expires_at) > utcnow()


def test_login_rejects_wrong_password(
    client: TestClient, db_session: Session, sent_tokens: list[str]
) -> None:
    _register(client)
    _verify_user(db_session)

    response = client.post(
        LOGIN_URL,
        json={"email": "ada@example.com", "password": "wrong-password"},
    )

    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid email or password"


def test_login_unknown_email_matches_wrong_password_response(
    client: TestClient, db_session: Session, sent_tokens: list[str]
) -> None:
    _register(client)
    _verify_user(db_session)

    wrong_password = client.post(
        LOGIN_URL,
        json={"email": "ada@example.com", "password": "wrong-password"},
    )
    unknown_email = client.post(
        LOGIN_URL,
        json={"email": "nobody@example.com", "password": PASSWORD},
    )

    assert unknown_email.status_code == wrong_password.status_code == 401
    assert unknown_email.json() == wrong_password.json()


def test_login_requires_verified_email(client: TestClient, sent_tokens: list[str]) -> None:
    _register(client)

    response = client.post(
        LOGIN_URL,
        json={"email": "ada@example.com", "password": PASSWORD},
    )

    assert response.status_code == 403
    assert response.json()["detail"] == "Email address is not verified"


def test_login_rejects_inactive_user(
    client: TestClient, db_session: Session, sent_tokens: list[str]
) -> None:
    _register(client)
    user = _verify_user(db_session)
    user.is_active = False
    db_session.commit()

    response = client.post(
        LOGIN_URL,
        json={"email": "ada@example.com", "password": PASSWORD},
    )

    assert response.status_code == 403
    assert response.json()["detail"] == "Account is inactive"


def test_refresh_rotates_tokens_and_revokes_old_one(
    client: TestClient, db_session: Session, sent_tokens: list[str]
) -> None:
    _register(client)
    _verify_user(db_session)
    first = _login(client)

    response = client.post(REFRESH_URL, json={"refresh_token": first["refresh_token"]})

    assert response.status_code == 200
    second = response.json()
    assert second["refresh_token"] != first["refresh_token"]

    db_session.expire_all()
    old = db_session.scalar(
        select(RefreshToken).where(RefreshToken.token_hash == hash_token(first["refresh_token"]))
    )
    assert old is not None
    assert old.revoked_at is not None

    new = db_session.scalar(
        select(RefreshToken).where(RefreshToken.token_hash == hash_token(second["refresh_token"]))
    )
    assert new is not None
    assert new.revoked_at is None

    reuse = client.post(REFRESH_URL, json={"refresh_token": first["refresh_token"]})
    assert reuse.status_code == 401

    # Replaying the revoked token is treated as theft and revokes its whole
    # family, so the token issued by the legitimate rotation is no longer valid.
    again = client.post(REFRESH_URL, json={"refresh_token": second["refresh_token"]})
    assert again.status_code == 401


def test_refresh_replay_revokes_entire_family(
    client: TestClient, db_session: Session, sent_tokens: list[str]
) -> None:
    _register(client)
    user = _verify_user(db_session)
    first = _login(client)
    second = client.post(REFRESH_URL, json={"refresh_token": first["refresh_token"]}).json()

    db_session.expire_all()
    family_id = db_session.scalar(
        select(RefreshToken.family_id).where(
            RefreshToken.token_hash == hash_token(first["refresh_token"])
        )
    )
    assert family_id is not None

    replay = client.post(REFRESH_URL, json={"refresh_token": first["refresh_token"]})
    assert replay.status_code == 401

    db_session.expire_all()
    family_tokens = db_session.scalars(
        select(RefreshToken).where(
            RefreshToken.user_id == user.id,
            RefreshToken.family_id == family_id,
        )
    ).all()
    assert len(family_tokens) == 2
    assert all(token.revoked_at is not None for token in family_tokens)

    newest = client.post(REFRESH_URL, json={"refresh_token": second["refresh_token"]})
    assert newest.status_code == 401


def test_refresh_replay_does_not_affect_other_login_family(
    client: TestClient, db_session: Session, sent_tokens: list[str]
) -> None:
    _register(client)
    _verify_user(db_session)
    first_login = _login(client)
    second_login = _login(client)

    first_rotated = client.post(
        REFRESH_URL, json={"refresh_token": first_login["refresh_token"]}
    ).json()

    replay = client.post(REFRESH_URL, json={"refresh_token": first_login["refresh_token"]})
    assert replay.status_code == 401

    first_newest = client.post(REFRESH_URL, json={"refresh_token": first_rotated["refresh_token"]})
    assert first_newest.status_code == 401

    other_family = client.post(REFRESH_URL, json={"refresh_token": second_login["refresh_token"]})
    assert other_family.status_code == 200


def test_refresh_replay_after_logout_revokes_family(
    client: TestClient, db_session: Session, sent_tokens: list[str]
) -> None:
    _register(client)
    user = _verify_user(db_session)
    tokens = _login(client)

    logout = client.post(LOGOUT_URL, json={"refresh_token": tokens["refresh_token"]})
    assert logout.status_code == 200

    replay = client.post(REFRESH_URL, json={"refresh_token": tokens["refresh_token"]})
    assert replay.status_code == 401

    db_session.expire_all()
    stored = db_session.scalar(select(RefreshToken).where(RefreshToken.user_id == user.id))
    assert stored is not None
    assert stored.revoked_at is not None


def test_refresh_expired_unrevoked_token_does_not_revoke_family(
    client: TestClient, db_session: Session, sent_tokens: list[str]
) -> None:
    _register(client)
    _verify_user(db_session)
    tokens = _login(client)

    db_session.expire_all()
    stored = db_session.scalar(
        select(RefreshToken).where(RefreshToken.token_hash == hash_token(tokens["refresh_token"]))
    )
    assert stored is not None
    stored.expires_at = utcnow() - timedelta(seconds=1)
    db_session.commit()

    response = client.post(REFRESH_URL, json={"refresh_token": tokens["refresh_token"]})
    assert response.status_code == 401

    db_session.expire_all()
    refreshed = db_session.scalar(
        select(RefreshToken).where(RefreshToken.token_hash == hash_token(tokens["refresh_token"]))
    )
    assert refreshed is not None
    assert refreshed.revoked_at is None


def test_refresh_rejects_unknown_token(client: TestClient) -> None:
    response = client.post(REFRESH_URL, json={"refresh_token": "not-a-real-refresh-token"})

    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid or expired refresh token"


def test_refresh_rejects_expired_token(
    client: TestClient, db_session: Session, sent_tokens: list[str]
) -> None:
    _register(client)
    _verify_user(db_session)
    tokens = _login(client)

    stored = db_session.scalar(
        select(RefreshToken).where(RefreshToken.token_hash == hash_token(tokens["refresh_token"]))
    )
    assert stored is not None
    stored.expires_at = utcnow() - timedelta(seconds=1)
    db_session.commit()

    response = client.post(REFRESH_URL, json={"refresh_token": tokens["refresh_token"]})

    assert response.status_code == 401


def test_logout_revokes_refresh_token(
    client: TestClient, db_session: Session, sent_tokens: list[str]
) -> None:
    _register(client)
    _verify_user(db_session)
    tokens = _login(client)

    response = client.post(LOGOUT_URL, json={"refresh_token": tokens["refresh_token"]})

    assert response.status_code == 200
    assert response.json()["message"] == "Logged out successfully"

    db_session.expire_all()
    stored = db_session.scalar(
        select(RefreshToken).where(RefreshToken.token_hash == hash_token(tokens["refresh_token"]))
    )
    assert stored is not None
    assert stored.revoked_at is not None

    refresh = client.post(REFRESH_URL, json={"refresh_token": tokens["refresh_token"]})
    assert refresh.status_code == 401

    repeat = client.post(LOGOUT_URL, json={"refresh_token": tokens["refresh_token"]})
    assert repeat.status_code == 200


def test_resend_verification_invalidates_old_tokens(
    client: TestClient, db_session: Session, sent_tokens: list[str]
) -> None:
    _register(client)
    old_token = sent_tokens[0]

    response = client.post(RESEND_URL, json={"email": "ada@example.com"})

    assert response.status_code == 200
    assert len(sent_tokens) == 2
    new_token = sent_tokens[1]
    assert new_token != old_token

    old_result = client.get(VERIFY_URL, params={"token": old_token})
    assert old_result.status_code == 400

    new_result = client.get(VERIFY_URL, params={"token": new_token})
    assert new_result.status_code == 200

    db_session.expire_all()
    user = db_session.scalar(select(User).where(User.email == "ada@example.com"))
    assert user is not None
    assert user.is_email_verified is True

    already_verified = client.post(RESEND_URL, json={"email": "ada@example.com"})
    assert already_verified.status_code == 200
    assert len(sent_tokens) == 2


def test_resend_verification_hides_account_state(
    client: TestClient, sent_tokens: list[str]
) -> None:
    response = client.post(RESEND_URL, json={"email": "nobody@example.com"})

    assert response.status_code == 200
    assert "If the account exists" in response.json()["message"]
    assert sent_tokens == []


def test_forgot_password_creates_hashed_reset_token(
    client: TestClient,
    db_session: Session,
    sent_tokens: list[str],
    sent_reset_tokens: list[str],
) -> None:
    _register(client)

    response = client.post(FORGOT_URL, json={"email": "ada@example.com"})

    assert response.status_code == 200
    assert len(sent_reset_tokens) == 1

    db_session.expire_all()
    token = db_session.scalar(
        select(EmailToken).where(EmailToken.purpose == PASSWORD_RESET_PURPOSE)
    )
    assert token is not None
    assert token.token_hash == hash_token(sent_reset_tokens[0])
    assert token.token_hash != sent_reset_tokens[0]
    assert token.used_at is None
    assert _as_utc(token.expires_at) > utcnow()


def test_forgot_password_hides_account_state(
    client: TestClient, sent_reset_tokens: list[str]
) -> None:
    response = client.post(FORGOT_URL, json={"email": "nobody@example.com"})

    assert response.status_code == 200
    assert "If the account exists" in response.json()["message"]
    assert sent_reset_tokens == []


def test_reset_password_updates_password_and_consumes_token(
    client: TestClient,
    db_session: Session,
    sent_tokens: list[str],
    sent_reset_tokens: list[str],
) -> None:
    _register(client)
    _verify_user(db_session)
    login_tokens = _login(client)

    client.post(FORGOT_URL, json={"email": "ada@example.com"})
    raw_token = sent_reset_tokens[0]

    response = client.post(
        RESET_URL,
        json={"token": raw_token, "new_password": NEW_PASSWORD},
    )

    assert response.status_code == 200
    assert response.json()["message"] == "Password reset successfully"

    db_session.expire_all()
    user = db_session.scalar(select(User).where(User.email == "ada@example.com"))
    assert user is not None
    assert verify_password(NEW_PASSWORD, user.password_hash)
    assert not verify_password(PASSWORD, user.password_hash)

    token = db_session.scalar(
        select(EmailToken).where(EmailToken.token_hash == hash_token(raw_token))
    )
    assert token is not None
    assert token.used_at is not None

    old_login = client.post(LOGIN_URL, json={"email": "ada@example.com", "password": PASSWORD})
    assert old_login.status_code == 401

    _login(client, password=NEW_PASSWORD)

    old_refresh = client.post(REFRESH_URL, json={"refresh_token": login_tokens["refresh_token"]})
    assert old_refresh.status_code == 401

    reuse = client.post(
        RESET_URL,
        json={"token": raw_token, "new_password": "another-password"},
    )
    assert reuse.status_code == 400


def test_reset_password_rejects_expired_token(
    client: TestClient,
    db_session: Session,
    sent_tokens: list[str],
    sent_reset_tokens: list[str],
) -> None:
    _register(client)
    client.post(FORGOT_URL, json={"email": "ada@example.com"})
    raw_token = sent_reset_tokens[0]

    db_session.expire_all()
    token = db_session.scalar(
        select(EmailToken).where(EmailToken.token_hash == hash_token(raw_token))
    )
    assert token is not None
    token.expires_at = utcnow() - timedelta(seconds=1)
    db_session.commit()

    response = client.post(
        RESET_URL,
        json={"token": raw_token, "new_password": NEW_PASSWORD},
    )

    assert response.status_code == 400
    db_session.expire_all()
    user = db_session.scalar(select(User).where(User.email == "ada@example.com"))
    assert user is not None
    assert verify_password(PASSWORD, user.password_hash)


def test_get_current_user_resolves_access_token(
    client: TestClient, db_session: Session, sent_tokens: list[str]
) -> None:
    _register(client)
    user = _verify_user(db_session)
    access_token = create_access_token(user.id, utcnow() + timedelta(minutes=5))
    credentials = HTTPAuthorizationCredentials(scheme="Bearer", credentials=access_token)

    current_user = get_current_user(credentials=credentials, db=db_session)

    assert current_user.id == user.id


def test_get_current_user_rejects_missing_or_bad_token(
    db_session: Session,
) -> None:
    with pytest.raises(HTTPException) as missing:
        get_current_user(credentials=None, db=db_session)
    assert missing.value.status_code == 401

    credentials = HTTPAuthorizationCredentials(scheme="Bearer", credentials="not-a-jwt")
    with pytest.raises(HTTPException) as invalid:
        get_current_user(credentials=credentials, db=db_session)
    assert invalid.value.status_code == 401


def test_get_current_admin_requires_admin_flag(
    client: TestClient, db_session: Session, sent_tokens: list[str]
) -> None:
    _register(client)
    user = _verify_user(db_session)

    user.is_admin = True
    db_session.commit()
    assert get_current_admin(user=user).id == user.id

    user.is_admin = False
    db_session.commit()
    with pytest.raises(HTTPException) as forbidden:
        get_current_admin(user=user)
    assert forbidden.value.status_code == 403


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_me_returns_current_user(
    client: TestClient, db_session: Session, sent_tokens: list[str]
) -> None:
    _register(client)
    user = _verify_user(db_session)
    access_token = create_access_token(user.id, utcnow() + timedelta(minutes=5))

    response = client.get(ME_URL, headers=_bearer(access_token))

    assert response.status_code == 200
    assert response.json() == {
        "id": str(user.id),
        "full_name": "Ada Lovelace",
        "email": "ada@example.com",
        "is_email_verified": True,
        "is_admin": False,
    }


def test_me_rejects_missing_token(client: TestClient) -> None:
    response = client.get(ME_URL)

    assert response.status_code == 401


def test_me_rejects_malformed_token(client: TestClient) -> None:
    response = client.get(ME_URL, headers=_bearer("not-a-jwt"))

    assert response.status_code == 401


def test_me_rejects_expired_token(
    client: TestClient, db_session: Session, sent_tokens: list[str]
) -> None:
    _register(client)
    user = _verify_user(db_session)
    access_token = create_access_token(user.id, utcnow() - timedelta(seconds=1))

    response = client.get(ME_URL, headers=_bearer(access_token))

    assert response.status_code == 401


def test_me_rejects_wrong_type_token(
    client: TestClient, db_session: Session, sent_tokens: list[str]
) -> None:
    _register(client)
    user = _verify_user(db_session)
    now = utcnow()
    wrong_type = jwt.encode(
        {
            "sub": str(user.id),
            "type": "refresh",
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(minutes=5)).timestamp()),
            "iss": settings.JWT_ISSUER,
        },
        settings.JWT_SECRET_KEY,
        algorithm=settings.JWT_ALGORITHM,
    )

    response = client.get(ME_URL, headers=_bearer(wrong_type))

    assert response.status_code == 401


def test_me_rejects_tampered_signature(
    client: TestClient, db_session: Session, sent_tokens: list[str]
) -> None:
    _register(client)
    user = _verify_user(db_session)
    access_token = create_access_token(user.id, utcnow() + timedelta(minutes=5))
    replacement = "a" if access_token[-1] != "a" else "b"
    tampered = access_token[:-1] + replacement

    response = client.get(ME_URL, headers=_bearer(tampered))

    assert response.status_code == 401


def test_me_rejects_wrong_issuer(
    client: TestClient, db_session: Session, sent_tokens: list[str]
) -> None:
    _register(client)
    user = _verify_user(db_session)
    now = utcnow()
    wrong_issuer = jwt.encode(
        {
            "sub": str(user.id),
            "type": "access",
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(minutes=5)).timestamp()),
            "iss": "another-service",
        },
        settings.JWT_SECRET_KEY,
        algorithm=settings.JWT_ALGORITHM,
    )

    response = client.get(ME_URL, headers=_bearer(wrong_issuer))

    assert response.status_code == 401


def test_me_rejects_inactive_user(
    client: TestClient, db_session: Session, sent_tokens: list[str]
) -> None:
    _register(client)
    user = _verify_user(db_session)
    user.is_active = False
    db_session.commit()
    access_token = create_access_token(user.id, utcnow() + timedelta(minutes=5))

    response = client.get(ME_URL, headers=_bearer(access_token))

    assert response.status_code == 401


def test_cleanup_deletes_expired_tokens_and_keeps_others(
    client: TestClient, db_session: Session, sent_tokens: list[str]
) -> None:
    _register(client)
    user = _verify_user(db_session)
    now = utcnow()

    db_session.add_all(
        [
            RefreshToken(
                user_id=user.id,
                family_id=uuid.uuid4(),
                token_hash=hash_token("expired-refresh"),
                expires_at=now - timedelta(days=8),
            ),
            RefreshToken(
                user_id=user.id,
                family_id=uuid.uuid4(),
                token_hash=hash_token("recently-revoked"),
                expires_at=now + timedelta(days=1),
                revoked_at=now - timedelta(days=1),
            ),
            RefreshToken(
                user_id=user.id,
                family_id=uuid.uuid4(),
                token_hash=hash_token("active-refresh"),
                expires_at=now + timedelta(days=10),
            ),
            EmailToken(
                user_id=user.id,
                token_hash=hash_token("expired-email"),
                expires_at=now - timedelta(days=8),
                purpose=EMAIL_VERIFICATION_PURPOSE,
            ),
            EmailToken(
                user_id=user.id,
                token_hash=hash_token("active-email"),
                expires_at=now + timedelta(days=1),
                purpose=EMAIL_VERIFICATION_PURPOSE,
            ),
        ]
    )
    db_session.commit()

    cleanup_expired_tokens(db_session)

    db_session.expire_all()
    remaining_refresh = set(
        db_session.scalars(
            select(RefreshToken.token_hash).where(RefreshToken.user_id == user.id)
        ).all()
    )
    remaining_email = set(
        db_session.scalars(select(EmailToken.token_hash).where(EmailToken.user_id == user.id)).all()
    )

    assert hash_token("expired-refresh") not in remaining_refresh
    assert hash_token("recently-revoked") in remaining_refresh
    assert hash_token("active-refresh") in remaining_refresh
    assert hash_token("expired-email") not in remaining_email
    assert hash_token("active-email") in remaining_email


def test_cleanup_respects_retention_window(
    client: TestClient, db_session: Session, sent_tokens: list[str]
) -> None:
    _register(client)
    user = _verify_user(db_session)
    now = utcnow()
    db_session.add(
        RefreshToken(
            user_id=user.id,
            family_id=uuid.uuid4(),
            token_hash=hash_token("eight-days-expired"),
            expires_at=now - timedelta(days=8),
        )
    )
    db_session.commit()

    cleanup_expired_tokens(db_session, retention_days=30)

    db_session.expire_all()
    still_there = db_session.scalar(
        select(RefreshToken.token_hash).where(
            RefreshToken.token_hash == hash_token("eight-days-expired")
        )
    )
    assert still_there is not None


def test_admin_route_allows_only_admins(
    client: TestClient, db_session: Session, sent_tokens: list[str]
) -> None:
    _register(client)
    user = _verify_user(db_session)

    admin_router = APIRouter()

    @admin_router.get("/test-admin")
    def admin_only(current_admin: User = Depends(get_current_admin)) -> dict[str, str]:
        return {"email": current_admin.email}

    test_app = FastAPI()
    test_app.include_router(admin_router)

    def override_get_db() -> Generator[Session, None, None]:
        yield db_session

    test_app.dependency_overrides[get_db] = override_get_db
    access_token = create_access_token(user.id, utcnow() + timedelta(minutes=5))

    with TestClient(test_app) as test_client:
        forbidden = test_client.get("/test-admin", headers=_bearer(access_token))
        assert forbidden.status_code == 403

        user.is_admin = True
        db_session.commit()
        allowed = test_client.get("/test-admin", headers=_bearer(access_token))
        assert allowed.status_code == 200
        assert allowed.json() == {"email": "ada@example.com"}
