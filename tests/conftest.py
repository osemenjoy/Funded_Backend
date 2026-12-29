from collections.abc import Generator

import pytest
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import Session, sessionmaker

from app.core.db import Base
from app.core.db_settings import database_settings
from app.modules.admin import models as admin_models  # noqa: F401
from app.modules.auth import models as auth_models  # noqa: F401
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
