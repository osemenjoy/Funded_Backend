import argparse
import sys
from pathlib import Path

from sqlalchemy import select

from app.core.db import SessionLocal
from app.modules.admin.audit import record_audit
from app.modules.auth.models import User
from app.modules.seed.importer import find_admin, run_seed
from app.modules.seed.validation import is_template_path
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


def seed_import(
    directory_text: str,
    admin_email: str,
    *,
    apply: bool,
    verify: bool,
    publish: bool,
) -> int:
    directory = Path(directory_text)
    if is_template_path(directory):
        print(
            f"Error: refusing to import files under seed/templates/ ({directory})",
            file=sys.stderr,
        )
        return 1
    with SessionLocal() as db:
        admin, error = find_admin(db, admin_email)
        if admin is None:
            print(error or "Error: admin user could not be resolved", file=sys.stderr)
            return 1
        run = run_seed(
            db,
            directory=directory,
            admin=admin,
            apply=apply,
            verify=verify,
            publish=publish,
        )
    print(run.format_report())
    if apply and not run.refused and directory.is_dir():
        report_path = directory / "last_run_report.txt"
        report_path.write_text(run.format_report() + "\n", encoding="utf-8")
    return 1 if run.failed else 0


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
    seed_parser = subparsers.add_parser(
        "seed", help="Validate and import a seed CSV batch"
    )
    seed_parser.add_argument(
        "--dir",
        dest="directory",
        default="seed/batch1",
        help="Seed batch directory (default: seed/batch1)",
    )
    seed_parser.add_argument(
        "--admin-email", required=True, help="Email of an active admin user"
    )
    seed_parser.add_argument(
        "--apply",
        action="store_true",
        help="Write changes (default is a dry run)",
    )
    seed_parser.add_argument(
        "--verify",
        action="store_true",
        help="Verify recently human-checked opportunities",
    )
    seed_parser.add_argument(
        "--publish",
        action="store_true",
        help="Publish verified opportunities",
    )
    args = parser.parse_args(argv)

    if args.command == "make-admin":
        return make_admin(args.email)
    if args.command == "check-verification":
        return check_verification()
    if args.command == "seed":
        return seed_import(
            args.directory,
            args.admin_email,
            apply=args.apply,
            verify=args.verify,
            publish=args.publish,
        )
    parser.error("Unknown command")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
