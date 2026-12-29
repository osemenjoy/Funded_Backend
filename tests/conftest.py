import uuid
from collections.abc import Generator
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings
from app.core.db import Base, get_db
from app.core.db_settings import database_settings
from app.core.security import create_access_token
from app.core.time import utcnow
from app.main import app
from app.modules.admin import models as admin_models  # noqa: F401
from app.modules.auth import models as auth_models  # noqa: F401
from app.modules.auth.models import User
from app.modules.funding import models as funding_models  # noqa: F401
from app.modules.professors import models as professor_models  # noqa: F401
from app.modules.sources import models as source_models  # noqa: F401
from app.modules.universities import models as university_models  # noqa: F401
from app.modules.verification import models as verification_models  # noqa: F401


class TestSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    DATABASE_URL_TEST: str


def _test_database_url() -> str:
    try:
        url = TestSettings().DATABASE_URL_TEST  # type: ignore[call-arg]
    except Exception as exc:
        raise RuntimeError(
            "DATABASE_URL_TEST must be set to a Postgres database used only for tests"
        ) from exc

    test_database = make_url(url).database
    dev_database = make_url(database_settings.DATABASE_URL).database
    if test_database == dev_database:
        raise RuntimeError("DATABASE_URL_TEST must not point at the development database")
    return url


@pytest.fixture(scope="session")
def test_engine() -> Generator[Engine, None, None]:
    engine = create_engine(_test_database_url(), pool_pre_ping=True)
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture()
def clean_schema(test_engine: Engine) -> Generator[None, None, None]:
    with test_engine.begin() as connection:
        connection.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        connection.execute(text("CREATE SCHEMA public"))
    Base.metadata.create_all(test_engine)
    yield
    with test_engine.begin() as connection:
        connection.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        connection.execute(text("CREATE SCHEMA public"))


@pytest.fixture()
def db_session(clean_schema: None, test_engine: Engine) -> Generator[Session, None, None]:
    testing_session = sessionmaker(bind=test_engine, autoflush=False, autocommit=False)
    db = testing_session()
    try:
        yield db
    finally:
        db.close()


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


def _make_user(db_session: Session, *, is_admin: bool) -> User:
    user = User(
        full_name="Admin User" if is_admin else "Normal User",
        email=f"{'admin' if is_admin else 'user'}-{uuid.uuid4().hex[:8]}@example.com",
        password_hash="not-a-real-hash",
        is_email_verified=True,
        is_active=True,
        is_admin=is_admin,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


@pytest.fixture()
def admin_user(db_session: Session) -> User:
    return _make_user(db_session, is_admin=True)


@pytest.fixture()
def non_admin_user(db_session: Session) -> User:
    return _make_user(db_session, is_admin=False)


def _auth_headers(user: User) -> dict[str, str]:
    token = create_access_token(user.id, utcnow() + timedelta(minutes=5))
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def admin_headers(admin_user: User) -> dict[str, str]:
    return _auth_headers(admin_user)


@pytest.fixture()
def non_admin_headers(non_admin_user: User) -> dict[str, str]:
    return _auth_headers(non_admin_user)
