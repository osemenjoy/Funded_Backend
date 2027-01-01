import csv
import shutil
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session, sessionmaker

from app import cli
from app.core.enums import VerificationStatus
from app.core.time import utcnow
from app.modules.admin.models import AdminAuditLog
from app.modules.auth.models import User
from app.modules.funding.models import (
    FundingCycle,
    FundingCycleUniversity,
    FundingOpportunity,
    InternationalEligibility,
    OpportunityStatus,
)
from app.modules.seed.importer import run_seed
from app.modules.seed.validation import (
    CYCLE_FILE,
    OPPORTUNITY_FILE,
    UNIVERSITY_FILE,
    validate_seed_directory,
)
from app.modules.universities.models import University
from app.modules.verification.models import VerificationHistory, VerificationMethod
from app.modules.verification.service import find_inconsistencies

FIXTURE_DIR = Path(__file__).parent / "fixtures" / "seed_batch"
TEMPLATES_DIR = Path(__file__).parent.parent / "seed" / "templates"

RowMutator = Callable[[list[dict[str, str]]], list[dict[str, str]]]


def _copy_batch(tmp_path: Path) -> Path:
    destination = tmp_path / "batch"
    shutil.copytree(FIXTURE_DIR, destination)
    return destination


def _rewrite_csv(path: Path, mutator: RowMutator) -> None:
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        assert reader.fieldnames is not None
        fieldnames = list(reader.fieldnames)
        rows = list(reader)
    rows = mutator(rows)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def _set_opportunity_row(
    directory: Path,
    slug: str,
    **updates: str,
) -> None:
    def mutate(rows: list[dict[str, str]]) -> list[dict[str, str]]:
        for row in rows:
            if row["slug"] == slug:
                row.update(updates)
        return rows

    _rewrite_csv(directory / OPPORTUNITY_FILE, mutate)


def _append_opportunity(directory: Path, **values: str) -> None:
    defaults = {
        "slug": "fixture-extra-opportunity",
        "title": "Fixture Extra Opportunity",
        "funding_type": "grant",
        "provider_name": "Fixture Provider",
        "provider_type": "government",
        "description": "Fixture extra description.",
        "funding_coverage": "full",
        "official_url": "https://fixture-extra.test",
        "source_url": "https://fixture-extra.test",
        "international_eligibility": "unknown",
        "eligible_degree_levels": "phd",
        "university_slugs": "fixture-university-one",
        "checked_on": "2026-01-01",
        "human_checked": "no",
    }
    defaults.update(values)

    def mutate(rows: list[dict[str, str]]) -> list[dict[str, str]]:
        rows.append(defaults)
        return rows

    _rewrite_csv(directory / OPPORTUNITY_FILE, mutate)


def _run_cli(
    monkeypatch: pytest.MonkeyPatch,
    db_session: Session,
    capsys: pytest.CaptureFixture[str],
    args: list[str],
) -> tuple[int, str, str]:
    testing_session = sessionmaker(bind=db_session.get_bind(), autoflush=False, autocommit=False)
    monkeypatch.setattr(cli, "SessionLocal", testing_session)
    code = cli.main(args)
    captured = capsys.readouterr()
    db_session.expire_all()
    return code, captured.out, captured.err


def _seed_cli(
    monkeypatch: pytest.MonkeyPatch,
    db_session: Session,
    capsys: pytest.CaptureFixture[str],
    directory: Path,
    admin_email: str,
    *flags: str,
) -> tuple[int, str, str]:
    return _run_cli(
        monkeypatch,
        db_session,
        capsys,
        ["seed", "--dir", str(directory), "--admin-email", admin_email, *flags],
    )


def _count(db_session: Session, model: type[object]) -> int:
    return db_session.scalar(select(func.count()).select_from(model)) or 0


def test_dry_run_writes_nothing(
    db_session: Session,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    directory = _copy_batch(tmp_path)
    code, out, err = _seed_cli(
        monkeypatch, db_session, capsys, directory, admin_user.email
    )
    assert code == 0, out + err
    assert "DRY RUN" in out
    assert "WOULD CREATE" in out
    assert "Summary:" in out
    assert not (directory / "last_run_report.txt").exists()
    assert _count(db_session, University) == 0
    assert _count(db_session, FundingOpportunity) == 0
    assert _count(db_session, FundingCycle) == 0
    assert _count(db_session, AdminAuditLog) == 0


def test_apply_creates_expected_rows_and_report(
    db_session: Session,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    directory = _copy_batch(tmp_path)
    code, out, err = _seed_cli(
        monkeypatch, db_session, capsys, directory, admin_user.email, "--apply"
    )
    assert code == 0, out + err
    assert "CREATED" in out

    universities = list(db_session.scalars(select(University)).all())
    opportunities = list(db_session.scalars(select(FundingOpportunity)).all())
    cycles = list(db_session.scalars(select(FundingCycle)).all())
    assert {uni.slug for uni in universities} == {
        "fixture-university-one",
        "fixture-university-two",
    }
    assert len(opportunities) == 2
    assert len(cycles) == 2
    assert all(opp.status is OpportunityStatus.DRAFT for opp in opportunities)
    assert all(
        opp.verification_status is VerificationStatus.UNVERIFIED for opp in opportunities
    )
    by_slug = {opp.slug: opp for opp in opportunities}
    assert (
        by_slug["fixture-bursary-two"].international_eligibility
        is InternationalEligibility.UNKNOWN
    )
    assert by_slug["fixture-scholarship-one"].eligible_degree_levels == ["masters", "phd"]

    university_by_slug = {uni.slug: uni for uni in universities}
    cycle_by_key = {(cycle.cycle_name, cycle.academic_year): cycle for cycle in cycles}
    links = list(db_session.scalars(select(FundingCycleUniversity)).all())
    assert len(links) == 2
    fall = cycle_by_key[("Fall", "2026/2027")]
    winter = cycle_by_key[("Winter", "2027/2028")]
    assert {
        (link.funding_cycle_id, link.university_id) for link in links
    } == {
        (fall.id, university_by_slug["fixture-university-one"].id),
        (winter.id, university_by_slug["fixture-university-two"].id),
    }

    audits = list(db_session.scalars(select(AdminAuditLog)).all())
    assert len(audits) == 6
    assert {audit.action for audit in audits} == {"create"}
    assert all(audit.admin_user_id == admin_user.id for audit in audits)

    report = directory / "last_run_report.txt"
    assert report.is_file()
    assert "Summary:" in report.read_text(encoding="utf-8")


def test_apply_twice_is_idempotent(
    db_session: Session,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    directory = _copy_batch(tmp_path)
    first_code, first_out, first_err = _seed_cli(
        monkeypatch, db_session, capsys, directory, admin_user.email, "--apply"
    )
    assert first_code == 0, first_out + first_err
    audit_count = _count(db_session, AdminAuditLog)
    assert audit_count == 6

    second_code, second_out, second_err = _seed_cli(
        monkeypatch, db_session, capsys, directory, admin_user.email, "--apply"
    )
    assert second_code == 0, second_out + second_err
    assert "UNCHANGED" in second_out
    assert "CREATED" not in second_out
    assert "UPDATED" not in second_out
    assert _count(db_session, AdminAuditLog) == audit_count
    assert _count(db_session, University) == 2
    assert _count(db_session, FundingOpportunity) == 2
    assert _count(db_session, FundingCycle) == 2


def test_changed_row_is_updated_through_service(
    db_session: Session,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    directory = _copy_batch(tmp_path)
    assert _seed_cli(
        monkeypatch, db_session, capsys, directory, admin_user.email, "--apply"
    )[0] == 0
    before_audits = _count(db_session, AdminAuditLog)

    _rewrite_csv(
        directory / UNIVERSITY_FILE,
        lambda rows: [
            {**row, "name": "Renamed University"} if row["slug"] == "fixture-university-one"
            else row
            for row in rows
        ],
    )
    _set_opportunity_row(
        directory,
        "fixture-scholarship-one",
        title="Updated Scholarship Title",
    )
    _rewrite_csv(
        directory / CYCLE_FILE,
        lambda rows: [
            {**row, "amount_max": "20000"} if row["cycle_name"] == "Fall" else row
            for row in rows
        ],
    )

    code, out, err = _seed_cli(
        monkeypatch, db_session, capsys, directory, admin_user.email, "--apply"
    )
    assert code == 0, out + err
    assert "UPDATED" in out
    db_session.expire_all()
    university = db_session.scalar(
        select(University).where(University.slug == "fixture-university-one")
    )
    assert university is not None and university.name == "Renamed University"
    opportunity = db_session.scalar(
        select(FundingOpportunity).where(FundingOpportunity.slug == "fixture-scholarship-one")
    )
    assert opportunity is not None and opportunity.title == "Updated Scholarship Title"
    cycle = db_session.scalar(
        select(FundingCycle).where(FundingCycle.cycle_name == "Fall")
    )
    assert cycle is not None and str(cycle.amount_max) == "20000.00"
    update_audits = list(
        db_session.scalars(
            select(AdminAuditLog).where(AdminAuditLog.action == "update")
        ).all()
    )
    assert len(update_audits) == 3
    assert _count(db_session, AdminAuditLog) == before_audits + 3


def test_bad_rows_reported_with_row_numbers_and_good_rows_continue(
    db_session: Session,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    directory = _copy_batch(tmp_path)

    def add_bad_university(rows: list[dict[str, str]]) -> list[dict[str, str]]:
        rows.append(
            {
                "slug": "fixture-bad-province",
                "name": "Bad Province University",
                "country": "Canada",
                "province": "ZZ",
                "city": "Nowhere",
                "website_url": "https://bad.test",
                "institution_type": "public",
            }
        )
        return rows

    _rewrite_csv(directory / UNIVERSITY_FILE, add_bad_university)
    _append_opportunity(
        directory,
        slug="fixture-bad-opportunity",
        title="",
        funding_type="not_a_type",
        official_url="not-a-url",
    )

    def add_bad_cycles(rows: list[dict[str, str]]) -> list[dict[str, str]]:
        rows.append(
            {
                "opportunity_slug": "fixture-scholarship-one",
                "cycle_name": "Bad",
                "academic_year": "2028/2029",
                "intake": "",
                "application_open_date": "2027-05-01",
                "application_deadline": "2027-01-01",
                "amount_min": "9000",
                "amount_max": "1000",
                "currency": "CAD",
                "international_eligibility": "yes",
                "application_url": "https://fixture-one.test/bad/apply",
                "source_url": "https://fixture-one.test/opp1",
            }
        )
        return rows

    _rewrite_csv(directory / CYCLE_FILE, add_bad_cycles)

    code, out, err = _seed_cli(
        monkeypatch, db_session, capsys, directory, admin_user.email, "--apply"
    )
    assert code == 1
    assert "universities.csv row 4" in out
    assert "province" in out
    assert "opportunities.csv row 4" in out
    assert "cycles.csv row 4" in out
    assert "application_deadline must not be before application_open_date" in out
    assert "amount_min must not be greater than amount_max" in out

    db_session.expire_all()
    assert _count(db_session, University) == 2
    assert _count(db_session, FundingOpportunity) == 2
    assert _count(db_session, FundingCycle) == 2
    assert db_session.scalar(
        select(University).where(University.slug == "fixture-bad-province")
    ) is None
    assert db_session.scalar(
        select(FundingOpportunity).where(
            FundingOpportunity.slug == "fixture-bad-opportunity"
        )
    ) is None
    assert db_session.scalar(
        select(FundingCycle).where(FundingCycle.cycle_name == "Bad")
    ) is None


def test_example_slugs_and_templates_directory_are_refused(
    db_session: Session,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    directory = _copy_batch(tmp_path)
    _append_opportunity(
        directory,
        slug="example-refused-opportunity",
        title="Refused Example Opportunity",
    )
    code, out, err = _seed_cli(
        monkeypatch, db_session, capsys, directory, admin_user.email, "--apply"
    )
    assert code == 1
    assert "example-" in out
    assert "refused" in out
    db_session.expire_all()
    assert db_session.scalar(
        select(FundingOpportunity).where(
            FundingOpportunity.slug == "example-refused-opportunity"
        )
    ) is None
    # Good rows are still imported.
    assert _count(db_session, FundingOpportunity) == 2

    # Template directory is refused as a whole before any writes.
    code, out, err = _seed_cli(
        monkeypatch,
        db_session,
        capsys,
        TEMPLATES_DIR,
        admin_user.email,
        "--apply",
    )
    assert code == 1
    assert "refusing" in err
    db_session.expire_all()
    assert _count(db_session, FundingOpportunity) == 2
    assert _count(db_session, University) == 2


def test_verify_skips_unchecked_and_old_rows_and_verifies_qualifying_rows(
    db_session: Session,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    today = utcnow().date()
    old_date = (today - timedelta(days=8)).isoformat()
    directory = _copy_batch(tmp_path)
    _set_opportunity_row(
        directory,
        "fixture-scholarship-one",
        human_checked="yes",
        checked_on=today.isoformat(),
    )
    _set_opportunity_row(
        directory,
        "fixture-bursary-two",
        human_checked="no",
        checked_on="",
    )
    _append_opportunity(
        directory,
        slug="fixture-old-check",
        title="Old Check Opportunity",
        human_checked="yes",
        checked_on=old_date,
    )

    code, out, err = _seed_cli(
        monkeypatch,
        db_session,
        capsys,
        directory,
        admin_user.email,
        "--apply",
        "--verify",
    )
    assert code == 0, out + err
    assert "VERIFIED" in out
    assert "human_checked is not yes" in out
    assert "older than 7 days" in out

    db_session.expire_all()
    qualifying = db_session.scalar(
        select(FundingOpportunity).where(FundingOpportunity.slug == "fixture-scholarship-one")
    )
    unchecked = db_session.scalar(
        select(FundingOpportunity).where(FundingOpportunity.slug == "fixture-bursary-two")
    )
    old = db_session.scalar(
        select(FundingOpportunity).where(FundingOpportunity.slug == "fixture-old-check")
    )
    assert qualifying is not None and unchecked is not None and old is not None
    assert qualifying.verification_status is VerificationStatus.VERIFIED
    assert qualifying.verified_at is not None
    assert unchecked.verification_status is VerificationStatus.UNVERIFIED
    assert unchecked.verified_at is None
    assert old.verification_status is VerificationStatus.UNVERIFIED
    assert old.verified_at is None

    histories = list(
        db_session.scalars(
            select(VerificationHistory).where(
                VerificationHistory.funding_opportunity_id == qualifying.id
            )
        ).all()
    )
    assert len(histories) == 1
    history = histories[0]
    assert history.verification_status is VerificationStatus.VERIFIED
    assert history.verification_method is VerificationMethod.MANUAL
    assert history.verified_by == admin_user.id
    assert history.evidence_url == qualifying.source_url
    assert history.notes == f"Seed batch import {today.isoformat()}"

    assert (
        db_session.scalar(
            select(func.count())
            .select_from(VerificationHistory)
            .where(VerificationHistory.funding_opportunity_id == unchecked.id)
        )
        == 0
    )
    assert (
        db_session.scalar(
            select(func.count())
            .select_from(VerificationHistory)
            .where(VerificationHistory.funding_opportunity_id == old.id)
        )
        == 0
    )
    verify_audits = list(
        db_session.scalars(
            select(AdminAuditLog).where(
                AdminAuditLog.entity_id == qualifying.id,
                AdminAuditLog.action == "verify",
            )
        ).all()
    )
    assert len(verify_audits) == 1
    assert verify_audits[0].admin_user_id == admin_user.id


def test_publish_only_verified_rows_and_reports_blocked(
    db_session: Session,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    today = utcnow().date()
    directory = _copy_batch(tmp_path)
    _set_opportunity_row(
        directory,
        "fixture-scholarship-one",
        human_checked="yes",
        checked_on=today.isoformat(),
    )

    code, out, err = _seed_cli(
        monkeypatch,
        db_session,
        capsys,
        directory,
        admin_user.email,
        "--apply",
        "--verify",
        "--publish",
    )
    assert code == 0, out + err
    db_session.expire_all()
    published = db_session.scalar(
        select(FundingOpportunity).where(FundingOpportunity.slug == "fixture-scholarship-one")
    )
    unpublished = db_session.scalar(
        select(FundingOpportunity).where(FundingOpportunity.slug == "fixture-bursary-two")
    )
    assert published is not None and unpublished is not None
    assert published.status is OpportunityStatus.PUBLISHED
    assert unpublished.status is OpportunityStatus.DRAFT
    assert "blocked: verification_status is not verified" in out
    publish_audits = list(
        db_session.scalars(
            select(AdminAuditLog).where(AdminAuditLog.action == "publish")
        ).all()
    )
    assert len(publish_audits) == 1
    assert publish_audits[0].entity_id == published.id


def test_publish_gate_rejection_is_reported_not_forced(
    db_session: Session,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    today = utcnow().date()
    directory = _copy_batch(tmp_path)
    _set_opportunity_row(
        directory,
        "fixture-scholarship-one",
        human_checked="yes",
        checked_on=today.isoformat(),
    )
    _set_opportunity_row(
        directory,
        "fixture-bursary-two",
        human_checked="yes",
        checked_on=today.isoformat(),
    )
    code, out, err = _seed_cli(
        monkeypatch, db_session, capsys, directory, admin_user.email, "--apply", "--verify"
    )
    assert code == 0, out + err

    # Break the cached verified_at directly so the publish gate rejects this row.
    db_session.execute(
        text(
            "UPDATE funding_opportunities SET verified_at = NULL WHERE slug = :slug"
        ),
        {"slug": "fixture-bursary-two"},
    )
    db_session.commit()
    _set_opportunity_row(
        directory,
        "fixture-bursary-two",
        human_checked="no",
        checked_on="",
    )

    code, out, err = _seed_cli(
        monkeypatch, db_session, capsys, directory, admin_user.email, "--apply", "--publish"
    )
    assert code == 1
    assert "BLOCKED" in out
    assert "verified_at is required" in out
    db_session.expire_all()
    first = db_session.scalar(
        select(FundingOpportunity).where(FundingOpportunity.slug == "fixture-scholarship-one")
    )
    second = db_session.scalar(
        select(FundingOpportunity).where(FundingOpportunity.slug == "fixture-bursary-two")
    )
    assert first is not None and first.status is OpportunityStatus.PUBLISHED
    assert second is not None and second.status is OpportunityStatus.DRAFT


def test_full_run_is_idempotent_and_consistency_check_passes(
    db_session: Session,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    today = utcnow().date()
    directory = _copy_batch(tmp_path)
    _set_opportunity_row(
        directory,
        "fixture-scholarship-one",
        human_checked="yes",
        checked_on=today.isoformat(),
    )
    flags = ("--apply", "--verify", "--publish")
    first_code, first_out, first_err = _seed_cli(
        monkeypatch, db_session, capsys, directory, admin_user.email, *flags
    )
    assert first_code == 0, first_out + first_err

    audit_count = _count(db_session, AdminAuditLog)
    history_count = _count(db_session, VerificationHistory)
    assert history_count == 1
    assert find_inconsistencies(db_session) == []

    second_code, second_out, second_err = _seed_cli(
        monkeypatch, db_session, capsys, directory, admin_user.email, *flags
    )
    assert second_code == 0, second_out + second_err
    assert "UNCHANGED" in second_out
    assert "VERIFIED" not in second_out
    assert "PUBLISHED" not in second_out
    assert _count(db_session, AdminAuditLog) == audit_count
    assert _count(db_session, VerificationHistory) == history_count
    assert find_inconsistencies(db_session) == []

    check_code, check_out, check_err = _run_cli(
        monkeypatch, db_session, capsys, ["check-verification"]
    )
    assert check_code == 0, check_out + check_err
    assert "No verification inconsistencies found" in check_out


def test_non_admin_unknown_and_inactive_admin_emails_are_refused(
    db_session: Session,
    admin_user: User,
    non_admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    directory = _copy_batch(tmp_path)

    code, out, err = _seed_cli(
        monkeypatch, db_session, capsys, directory, non_admin_user.email, "--apply"
    )
    assert code == 1
    assert "not an admin" in err
    assert _count(db_session, University) == 0

    code, out, err = _seed_cli(
        monkeypatch, db_session, capsys, directory, "nobody@example.com", "--apply"
    )
    assert code == 1
    assert "no user found" in err
    assert _count(db_session, University) == 0

    admin_user.is_active = False
    db_session.commit()
    code, out, err = _seed_cli(
        monkeypatch, db_session, capsys, directory, admin_user.email, "--apply"
    )
    assert code == 1
    assert "inactive" in err
    assert _count(db_session, University) == 0


def test_validation_reports_all_problem_categories_and_writes_nothing(
    db_session: Session, tmp_path: Path
) -> None:
    directory = _copy_batch(tmp_path)

    def add_bad_universities(rows: list[dict[str, str]]) -> list[dict[str, str]]:
        rows.extend(
            [
                {
                    "slug": "fixture-university-one",
                    "name": "Duplicate Slug",
                    "country": "Canada",
                    "province": "ON",
                    "city": "Testville",
                    "website_url": "https://dup.test",
                    "institution_type": "public",
                },
                {
                    "slug": "fixture-bad-province",
                    "name": "Bad Province",
                    "country": "Canada",
                    "province": "ZZ",
                    "city": "Nowhere",
                    "website_url": "ftp://bad.test",
                    "institution_type": "public",
                },
            ]
        )
        return rows

    _rewrite_csv(directory / UNIVERSITY_FILE, add_bad_universities)

    def add_bad_opportunities(rows: list[dict[str, str]]) -> list[dict[str, str]]:
        base = dict(rows[0])
        rows.extend(
            [
                {
                    **base,
                    "slug": "fixture-supervisor",
                    "funding_type": "supervisor_funded_position",
                },
                {
                    **base,
                    "slug": "fixture-missing-title",
                    "title": "",
                },
                {
                    **base,
                    "slug": "fixture-bad-intl",
                    "international_eligibility": "maybe",
                },
                {
                    **base,
                    "slug": "fixture-bad-url",
                    "official_url": "not-a-url",
                },
                {
                    **base,
                    "slug": "fixture-bad-date",
                    "checked_on": "01-02-2026",
                },
                {
                    **base,
                    "slug": "fixture-bad-university-ref",
                    "university_slugs": "missing-university",
                },
                {
                    **base,
                    "slug": "fixture-scholarship-one",
                },
            ]
        )
        return rows

    _rewrite_csv(directory / OPPORTUNITY_FILE, add_bad_opportunities)

    def add_bad_cycles(rows: list[dict[str, str]]) -> list[dict[str, str]]:
        base = dict(rows[0])
        rows.extend(
            [
                {
                    **base,
                    "opportunity_slug": "missing-opportunity",
                    "cycle_name": "Missing Parent",
                },
                {
                    **base,
                    "cycle_name": "Bad Date",
                    "application_open_date": "2027-05-01",
                    "application_deadline": "2027-01-01",
                },
                {
                    **base,
                    "cycle_name": "Bad Amounts",
                    "amount_min": "9000",
                    "amount_max": "1000",
                },
                {
                    **base,
                    "cycle_name": "Fall",
                    "academic_year": "2026/2027",
                },
            ]
        )
        return rows

    _rewrite_csv(directory / CYCLE_FILE, add_bad_cycles)

    result = validate_seed_directory(db_session, directory)
    messages = "\n".join(issue.format() for issue in result.issues)
    assert not result.valid
    assert "missing required field" in messages
    assert "supervisor_funded_position is rejected" in messages
    assert "international_eligibility must be yes, no, or unknown" in messages
    assert "valid http or https URL" in messages
    assert "valid date in YYYY-MM-DD format" in messages
    assert "application_deadline must not be before application_open_date" in messages
    assert "amount_min must not be greater than amount_max" in messages
    assert "duplicate slug" in messages
    assert "duplicate cycle" in messages
    assert "does not exist in universities.csv or the database" in messages
    assert "does not exist in opportunities.csv or the database" in messages
    assert "valid Canadian province or territory code" in messages
    assert "universities.csv row 4" in messages
    assert "opportunities.csv row 4" in messages
    assert "cycles.csv row 4" in messages
    assert _count(db_session, University) == 0
    assert _count(db_session, FundingOpportunity) == 0
    assert _count(db_session, FundingCycle) == 0
    assert _count(db_session, AdminAuditLog) == 0

    blank_intl = next(
        row
        for row in result.data.opportunities
        if row.slug == "fixture-bursary-two"
    )
    assert blank_intl.international_eligibility is InternationalEligibility.UNKNOWN


def test_validation_accepts_university_and_opportunity_that_exist_in_database(
    db_session: Session, admin_user: User, tmp_path: Path
) -> None:
    directory = _copy_batch(tmp_path)
    # Import the fixture first, then validate a batch referencing existing rows.
    testing_session = sessionmaker(bind=db_session.get_bind(), autoflush=False, autocommit=False)
    with testing_session() as run_db:
        admin = run_db.get(User, admin_user.id)
        assert admin is not None
        run_seed(
            run_db,
            directory=directory,
            admin=admin,
            apply=True,
            verify=False,
            publish=False,
        )
    db_session.expire_all()
    result = validate_seed_directory(db_session, directory)
    assert result.valid, "\n".join(issue.format() for issue in result.issues)
