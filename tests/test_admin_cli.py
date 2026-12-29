import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app import cli
from app.modules.admin.models import AdminAuditLog
from app.modules.auth.models import User


def _make_user(db_session: Session, *, verified: bool = True, active: bool = True) -> User:
    user = User(
        full_name="CLI User",
        email=f"cli-{uuid.uuid4().hex[:8]}@example.com",
        password_hash="not-a-real-hash",
        is_email_verified=verified,
        is_active=active,
        is_admin=False,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


def test_make_admin_promotes_verified_user_and_is_idempotent(
    db_session: Session, monkeypatch, capsys
) -> None:
    user = _make_user(db_session)
    testing_session = sessionmaker(bind=db_session.get_bind(), autoflush=False, autocommit=False)
    monkeypatch.setattr(cli, "SessionLocal", testing_session)

    assert cli.main(["make-admin", user.email]) == 0
    output = capsys.readouterr().out
    assert "now an admin" in output

    db_session.expire_all()
    refreshed = db_session.get(User, user.id)
    assert refreshed is not None
    assert refreshed.is_admin is True
    audits = list(
        db_session.scalars(
            select(AdminAuditLog)
            .where(AdminAuditLog.entity_id == user.id)
            .order_by(AdminAuditLog.created_at.asc())
        ).all()
    )
    assert len(audits) == 1
    assert audits[0].admin_user_id is None
    assert audits[0].action == "make_admin"
    assert audits[0].entity_type == "user"
    assert audits[0].changes == {"is_admin": {"from": False, "to": True}}

    assert cli.main(["make-admin", user.email]) == 0
    capsys.readouterr()
    db_session.expire_all()
    still_admin = db_session.get(User, user.id)
    assert still_admin is not None and still_admin.is_admin is True
    audit_count = db_session.scalar(
        select(func.count()).select_from(AdminAuditLog).where(AdminAuditLog.entity_id == user.id)
    )
    assert audit_count == 2


def test_make_admin_refuses_unknown_unverified_and_inactive_users(
    db_session: Session, monkeypatch, capsys
) -> None:
    testing_session = sessionmaker(bind=db_session.get_bind(), autoflush=False, autocommit=False)
    monkeypatch.setattr(cli, "SessionLocal", testing_session)

    assert cli.main(["make-admin", "nobody@example.com"]) == 1
    assert "no user found" in capsys.readouterr().err

    unverified = _make_user(db_session, verified=False)
    assert cli.main(["make-admin", unverified.email]) == 1
    assert "not verified" in capsys.readouterr().err

    inactive = _make_user(db_session, active=False)
    assert cli.main(["make-admin", inactive.email]) == 1
    assert "inactive" in capsys.readouterr().err

    db_session.expire_all()
    for user in (unverified, inactive):
        refreshed = db_session.get(User, user.id)
        assert refreshed is not None and refreshed.is_admin is False
    assert db_session.scalar(select(func.count()).select_from(AdminAuditLog)) == 0
