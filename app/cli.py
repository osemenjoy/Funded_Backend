import argparse
import sys

from sqlalchemy import select

from app.core.db import SessionLocal
from app.modules.admin.audit import record_audit
from app.modules.auth.models import User
from app.modules.verification.service import InconsistencyCategory, find_inconsistencies


def make_admin(email: str) -> int:
    normalized_email = email.strip().lower()
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.email == normalized_email))
        if user is None:
            print(f"Error: no user found with email {normalized_email}", file=sys.stderr)
            return 1
        if not user.is_email_verified:
            print(f"Error: user {normalized_email} is not verified", file=sys.stderr)
            return 1
        if not user.is_active:
            print(f"Error: user {normalized_email} is inactive", file=sys.stderr)
            return 1

        changes: dict[str, dict[str, object]] | None = None
        if not user.is_admin:
            changes = {"is_admin": {"from": False, "to": True}}
            user.is_admin = True
        record_audit(db, None, "make_admin", "user", user.id, changes)
        db.commit()
    print(f"User {normalized_email} is now an admin")
    return 0


def check_verification() -> int:
    with SessionLocal() as db:
        inconsistencies = find_inconsistencies(db)
    if not inconsistencies:
        print("No verification inconsistencies found")
        return 0
    unexplainable = [
        item for item in inconsistencies if item.category is InconsistencyCategory.UNEXPLAINED_STATE
    ]
    mismatches = [
        item for item in inconsistencies if item.category is InconsistencyCategory.MISMATCH
    ]
    for heading, items in (
        ("UNEXPLAINED STATE", unexplainable),
        ("MISMATCH", mismatches),
    ):
        if not items:
            continue
        print(f"{heading} ({len(items)}):")
        for item in items:
            print(
                f"  {item.target_type.value} {item.target_id} "
                f"({item.display_name}): status={item.actual_status.value} "
                f"expected={item.expected_status.value}; "
                f"verified_at={item.actual_verified_at} "
                f"expected={item.expected_verified_at}"
            )
    print(
        f"Found {len(unexplainable)} unexplained state and "
        f"{len(mismatches)} mismatch verification inconsistenc(ies)"
    )
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    subparsers = parser.add_subparsers(dest="command", required=True)
    make_admin_parser = subparsers.add_parser(
        "make-admin", help="Promote an existing verified user to admin"
    )
    make_admin_parser.add_argument("email", help="Email of the existing user")
    subparsers.add_parser(
        "check-verification",
        help="Check record verification state against verification history",
    )
    args = parser.parse_args(argv)

    if args.command == "make-admin":
        return make_admin(args.email)
    if args.command == "check-verification":
        return check_verification()
    parser.error("Unknown command")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
