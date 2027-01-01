"""Import validated seed CSV files through the service layer."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.enums import VerificationStatus
from app.core.errors import ConflictError
from app.core.time import utcnow
from app.modules.auth.models import User
from app.modules.funding.models import (
    FundingCycle,
    FundingCycleUniversity,
    FundingOpportunity,
    OpportunityStatus,
)
from app.modules.funding.schemas import (
    FundingCycleCreate,
    FundingCycleUpdate,
    FundingOpportunityCreate,
    FundingOpportunityUpdate,
)
from app.modules.funding.service import (
    create_cycle,
    create_opportunity,
    publish_opportunity,
    update_cycle,
    update_opportunity,
)
from app.modules.seed.validation import (
    CYCLE_FILE,
    OPPORTUNITY_FILE,
    UNIVERSITY_FILE,
    CycleSeed,
    OpportunitySeed,
    UniversitySeed,
    ValidationIssue,
    ValidationResult,
    is_template_path,
    validate_seed_directory,
)
from app.modules.universities.models import University
from app.modules.universities.schemas import UniversityCreate, UniversityUpdate
from app.modules.universities.service import create_university, update_university
from app.modules.verification.models import (
    VerificationHistory,
    VerificationMethod,
)
from app.modules.verification.service import record_verification

VERIFICATION_MAX_AGE_DAYS = 7
VERIFY_NOTES_PREFIX = "Seed batch import"


@dataclass(frozen=True)
class RowResult:
    step: str
    file: str
    row: int
    identifier: str
    category: str
    action: str
    message: str = ""

    def format(self) -> str:
        location = f"{self.file} row {self.row}"
        text = f"[{self.step}] {self.action} {self.identifier} ({location})"
        if self.message:
            text += f": {self.message}"
        return text


@dataclass
class StepCounts:
    created: int = 0
    updated: int = 0
    unchanged: int = 0
    skipped: int = 0
    failed: int = 0

    def add(self, category: str) -> None:
        if category == "created":
            self.created += 1
        elif category == "updated":
            self.updated += 1
        elif category == "unchanged":
            self.unchanged += 1
        elif category == "skipped":
            self.skipped += 1
        elif category == "failed":
            self.failed += 1
        else:  # pragma: no cover - internal invariant
            raise ValueError(f"Unknown outcome category: {category}")

    def total(self) -> int:
        return self.created + self.updated + self.unchanged + self.skipped + self.failed


@dataclass
class SeedRun:
    directory: Path
    apply: bool
    verify: bool
    publish: bool
    validation: ValidationResult
    results: list[RowResult] = field(default_factory=list)
    summaries: dict[str, StepCounts] = field(default_factory=dict)
    refused: bool = False

    @property
    def failed(self) -> bool:
        return bool(self.validation.issues) or any(
            result.category == "failed" for result in self.results
        )

    def add_result(
        self,
        step: str,
        file: str,
        row: int,
        identifier: str,
        category: str,
        action: str,
        message: str = "",
    ) -> None:
        self.results.append(
            RowResult(
                step=step,
                file=file,
                row=row,
                identifier=identifier,
                category=category,
                action=action,
                message=message,
            )
        )
        self.summaries.setdefault(step, StepCounts()).add(category)

    def format_summary_table(self) -> str:
        headers = ["Step", "created", "updated", "unchanged", "skipped", "failed"]
        rows: list[list[str]] = []
        total = StepCounts()
        for step, counts in self.summaries.items():
            rows.append(
                [
                    step,
                    str(counts.created),
                    str(counts.updated),
                    str(counts.unchanged),
                    str(counts.skipped),
                    str(counts.failed),
                ]
            )
            total.created += counts.created
            total.updated += counts.updated
            total.unchanged += counts.unchanged
            total.skipped += counts.skipped
            total.failed += counts.failed
        rows.append(
            [
                "TOTAL",
                str(total.created),
                str(total.updated),
                str(total.unchanged),
                str(total.skipped),
                str(total.failed),
            ]
        )
        widths = [
            max(len(headers[index]), *(len(row[index]) for row in rows))
            for index in range(len(headers))
        ]

        def fmt(row: list[str]) -> str:
            return "  ".join(value.ljust(widths[index]) for index, value in enumerate(row))

        lines = [fmt(headers), fmt(["-" * width for width in widths])]
        lines.extend(fmt(row) for row in rows)
        return "\n".join(lines)

    def format_report(self) -> str:
        lines: list[str] = []
        lines.append(
            f"{'APPLY' if self.apply else 'DRY RUN'} seed import for {self.directory}"
        )
        if self.validation.issues:
            lines.append("")
            lines.append(f"Validation issues ({len(self.validation.issues)}):")
            for issue in self.validation.issues:
                lines.append(issue.format())
        if self.results:
            lines.append("")
            lines.append("Row actions:")
            for result in self.results:
                lines.append(result.format())
        lines.append("")
        lines.append("Summary:")
        lines.append(self.format_summary_table())
        return "\n".join(lines)


@dataclass
class _OpportunityState:
    row: OpportunitySeed
    opportunity_id: uuid.UUID | None
    failed: bool
    would_create: bool
    effective_verified: bool = False
    effective_verified_at: bool = False


def _issue_messages(issues: list[ValidationIssue]) -> str:
    return "; ".join(issue.format() for issue in issues)


def _resolve_admin(db: Session, email: str) -> tuple[User | None, str | None]:
    normalized = email.strip().lower()
    user = db.scalar(select(User).where(User.email == normalized))
    if user is None:
        return None, f"Error: no user found with email {normalized}"
    if not user.is_active:
        return None, f"Error: user {normalized} is inactive"
    if not user.is_admin:
        return None, f"Error: user {normalized} is not an admin"
    return user, None


def find_admin(db: Session, email: str) -> tuple[User | None, str | None]:
    """Return a valid active admin user or an error message."""
    return _resolve_admin(db, email)


def _university_changes(existing: University, seed: UniversitySeed) -> dict[str, Any]:
    changes: dict[str, Any] = {}
    for field_name, seed_value in (
        ("name", seed.name),
        ("province", seed.province),
        ("city", seed.city),
        ("website_url", seed.website_url),
        ("institution_type", seed.institution_type),
    ):
        if getattr(existing, field_name) != seed_value:
            changes[field_name] = seed_value
    return changes


def _opportunity_changes(
    existing: FundingOpportunity, seed: OpportunitySeed
) -> dict[str, Any]:
    changes: dict[str, Any] = {}
    comparisons: list[tuple[str, Any]] = [
        ("title", seed.title),
        ("funding_type", seed.funding_type),
        ("provider_name", seed.provider_name),
        ("provider_type", seed.provider_type),
        ("description", seed.description),
        ("funding_coverage", seed.funding_coverage),
        ("official_url", seed.official_url),
        ("source_url", seed.source_url),
        ("international_eligibility", seed.international_eligibility),
        ("eligible_degree_levels", seed.eligible_degree_levels),
    ]
    for field_name, seed_value in comparisons:
        if getattr(existing, field_name) != seed_value:
            changes[field_name] = seed_value
    return changes


def _cycle_university_ids(db: Session, cycle_id: uuid.UUID) -> list[uuid.UUID]:
    return sorted(
        db.scalars(
            select(FundingCycleUniversity.university_id).where(
                FundingCycleUniversity.funding_cycle_id == cycle_id
            )
        ).all()
    )


def _cycle_changes(
    db: Session,
    existing: FundingCycle,
    seed: CycleSeed,
    university_ids: list[uuid.UUID] | None,
) -> dict[str, Any]:
    changes: dict[str, Any] = {}
    comparisons: list[tuple[str, Any]] = [
        ("intake", seed.intake),
        ("application_open_date", seed.application_open_date),
        ("application_deadline", seed.application_deadline),
        ("amount_min", seed.amount_min),
        ("amount_max", seed.amount_max),
        ("currency", seed.currency),
        ("international_eligibility", seed.international_eligibility),
        ("application_url", seed.application_url),
        ("source_url", seed.source_url),
    ]
    for field_name, seed_value in comparisons:
        if getattr(existing, field_name) != seed_value:
            changes[field_name] = seed_value
    if university_ids is not None:
        existing_university_ids = _cycle_university_ids(db, existing.id)
        if sorted(set(university_ids)) != existing_university_ids:
            changes["university_ids"] = sorted(set(university_ids))
    return changes


def _university_id_for_slug(db: Session, slug: str) -> uuid.UUID | None:
    ids = list(db.scalars(select(University.id).where(University.slug == slug)).all())
    if not ids:
        return None
    return sorted(ids)[0]


def _resolve_university_ids(
    db: Session,
    slugs: list[str],
    university_id_by_slug: dict[str, uuid.UUID],
) -> tuple[list[uuid.UUID], list[str]]:
    resolved: list[uuid.UUID] = []
    missing: list[str] = []
    for slug in slugs:
        if slug in university_id_by_slug:
            resolved.append(university_id_by_slug[slug])
            continue
        existing_id = _university_id_for_slug(db, slug)
        if existing_id is not None:
            resolved.append(existing_id)
            continue
        missing.append(slug)
    return sorted(set(resolved)), missing


def _latest_opportunity_history(
    db: Session, opportunity_id: uuid.UUID
) -> VerificationHistory | None:
    return db.scalar(
        select(VerificationHistory)
        .where(VerificationHistory.funding_opportunity_id == opportunity_id)
        .order_by(
            VerificationHistory.verified_at.desc(),
            VerificationHistory.created_at.desc(),
            VerificationHistory.id.desc(),
        )
        .limit(1)
    )


def _verify_notes(checked_on: date) -> str:
    return f"{VERIFY_NOTES_PREFIX} {checked_on.isoformat()}"


def _run_universities(
    db: Session,
    admin: User,
    validation: ValidationResult,
    run: SeedRun,
) -> dict[str, uuid.UUID]:
    university_id_by_slug: dict[str, uuid.UUID] = {}
    for seed in validation.data.universities:
        issues = validation.issues_for(UNIVERSITY_FILE, seed.row)
        if issues:
            run.add_result(
                "universities",
                UNIVERSITY_FILE,
                seed.row,
                seed.slug or "(blank)",
                "failed",
                "FAILED",
                _issue_messages(issues),
            )
            continue
        try:
            existing = db.scalar(
                select(University).where(
                    University.country == seed.country,
                    University.slug == seed.slug,
                )
            )
            if existing is None:
                if not run.apply:
                    run.add_result(
                        "universities",
                        UNIVERSITY_FILE,
                        seed.row,
                        seed.slug,
                        "created",
                        "WOULD CREATE",
                    )
                    continue
                created = create_university(
                    db,
                    admin,
                    UniversityCreate(
                        name=seed.name,
                        slug=seed.slug,
                        country=seed.country,
                        province=seed.province,
                        city=seed.city,
                        website_url=seed.website_url,
                        institution_type=seed.institution_type,
                    ),
                )
                university_id_by_slug[seed.slug] = created.id
                run.add_result(
                    "universities",
                    UNIVERSITY_FILE,
                    seed.row,
                    seed.slug,
                    "created",
                    "CREATED",
                )
                continue

            university_id_by_slug[seed.slug] = existing.id
            changes = _university_changes(existing, seed)
            if not changes:
                run.add_result(
                    "universities",
                    UNIVERSITY_FILE,
                    seed.row,
                    seed.slug,
                    "unchanged",
                    "UNCHANGED",
                )
                continue
            if not run.apply:
                run.add_result(
                    "universities",
                    UNIVERSITY_FILE,
                    seed.row,
                    seed.slug,
                    "updated",
                    "WOULD UPDATE",
                    ", ".join(sorted(changes)),
                )
                continue
            update_university(db, admin, existing.id, UniversityUpdate(**changes))
            run.add_result(
                "universities",
                UNIVERSITY_FILE,
                seed.row,
                seed.slug,
                "updated",
                "UPDATED",
                ", ".join(sorted(changes)),
            )
        except Exception as exc:  # noqa: BLE001 - per-row isolation
            db.rollback()
            run.add_result(
                "universities",
                UNIVERSITY_FILE,
                seed.row,
                seed.slug or "(blank)",
                "failed",
                "FAILED",
                str(exc),
            )
    return university_id_by_slug


def _run_opportunities(
    db: Session,
    admin: User,
    validation: ValidationResult,
    run: SeedRun,
) -> dict[str, _OpportunityState]:
    states: dict[str, _OpportunityState] = {}
    for seed in validation.data.opportunities:
        issues = validation.issues_for(OPPORTUNITY_FILE, seed.row)
        if issues:
            states[seed.slug] = _OpportunityState(
                row=seed,
                opportunity_id=None,
                failed=True,
                would_create=False,
            )
            run.add_result(
                "opportunities",
                OPPORTUNITY_FILE,
                seed.row,
                seed.slug or "(blank)",
                "failed",
                "FAILED",
                _issue_messages(issues),
            )
            continue
        try:
            existing = db.scalar(
                select(FundingOpportunity).where(FundingOpportunity.slug == seed.slug)
            )
            if existing is None:
                if not run.apply:
                    states[seed.slug] = _OpportunityState(
                        row=seed,
                        opportunity_id=None,
                        failed=False,
                        would_create=True,
                    )
                    run.add_result(
                        "opportunities",
                        OPPORTUNITY_FILE,
                        seed.row,
                        seed.slug,
                        "created",
                        "WOULD CREATE",
                    )
                    continue
                created = create_opportunity(
                    db,
                    admin,
                    FundingOpportunityCreate(
                        title=seed.title,
                        slug=seed.slug,
                        description=seed.description,
                        funding_type=seed.funding_type,
                        funding_coverage=seed.funding_coverage,
                        provider_name=seed.provider_name,
                        provider_type=seed.provider_type,
                        official_url=seed.official_url,
                        eligible_degree_levels=seed.eligible_degree_levels,
                        international_eligibility=seed.international_eligibility,
                        source_url=seed.source_url,
                    ),
                )
                states[seed.slug] = _OpportunityState(
                    row=seed,
                    opportunity_id=created.id,
                    failed=False,
                    would_create=False,
                )
                run.add_result(
                    "opportunities",
                    OPPORTUNITY_FILE,
                    seed.row,
                    seed.slug,
                    "created",
                    "CREATED",
                )
                continue

            states[seed.slug] = _OpportunityState(
                row=seed,
                opportunity_id=existing.id,
                failed=False,
                would_create=False,
            )
            changes = _opportunity_changes(existing, seed)
            if not changes:
                run.add_result(
                    "opportunities",
                    OPPORTUNITY_FILE,
                    seed.row,
                    seed.slug,
                    "unchanged",
                    "UNCHANGED",
                )
                continue
            if not run.apply:
                run.add_result(
                    "opportunities",
                    OPPORTUNITY_FILE,
                    seed.row,
                    seed.slug,
                    "updated",
                    "WOULD UPDATE",
                    ", ".join(sorted(changes)),
                )
                continue
            update_opportunity(
                db, admin, existing.id, FundingOpportunityUpdate(**changes)
            )
            run.add_result(
                "opportunities",
                OPPORTUNITY_FILE,
                seed.row,
                seed.slug,
                "updated",
                "UPDATED",
                ", ".join(sorted(changes)),
            )
        except Exception as exc:  # noqa: BLE001 - per-row isolation
            db.rollback()
            states[seed.slug] = _OpportunityState(
                row=seed,
                opportunity_id=None,
                failed=True,
                would_create=False,
            )
            run.add_result(
                "opportunities",
                OPPORTUNITY_FILE,
                seed.row,
                seed.slug or "(blank)",
                "failed",
                "FAILED",
                str(exc),
            )
    return states


def _opportunity_university_slugs(
    opportunity_slug: str, validation: ValidationResult
) -> list[str] | None:
    for seed in validation.data.opportunities:
        if seed.slug == opportunity_slug:
            return seed.university_slugs
    return None


def _run_cycles(
    db: Session,
    admin: User,
    validation: ValidationResult,
    run: SeedRun,
    university_id_by_slug: dict[str, uuid.UUID],
    opportunity_states: dict[str, _OpportunityState],
) -> None:
    for seed in validation.data.cycles:
        identifier = (
            f"{seed.opportunity_slug}/{seed.cycle_name}/{seed.academic_year}"
        )
        issues = validation.issues_for(CYCLE_FILE, seed.row)
        if issues:
            run.add_result(
                "cycles",
                CYCLE_FILE,
                seed.row,
                identifier,
                "failed",
                "FAILED",
                _issue_messages(issues),
            )
            continue
        try:
            state = opportunity_states.get(seed.opportunity_slug)
            opportunity_id: uuid.UUID | None = None
            new_parent = False
            if state is not None:
                if state.failed:
                    run.add_result(
                        "cycles",
                        CYCLE_FILE,
                        seed.row,
                        identifier,
                        "failed",
                        "FAILED",
                        "parent opportunity row failed",
                    )
                    continue
                if state.would_create:
                    new_parent = True
                else:
                    opportunity_id = state.opportunity_id
            else:
                existing_opportunity = db.scalar(
                    select(FundingOpportunity).where(
                        FundingOpportunity.slug == seed.opportunity_slug
                    )
                )
                if existing_opportunity is None:
                    run.add_result(
                        "cycles",
                        CYCLE_FILE,
                        seed.row,
                        identifier,
                        "failed",
                        "FAILED",
                        f"opportunity {seed.opportunity_slug!r} not found",
                    )
                    continue
                opportunity_id = existing_opportunity.id

            parent_university_slugs = _opportunity_university_slugs(
                seed.opportunity_slug, validation
            )
            resolved_university_ids: list[uuid.UUID] | None = None
            unresolved_university_slugs: list[str] = []
            if parent_university_slugs is not None:
                resolved_university_ids, unresolved_university_slugs = _resolve_university_ids(
                    db,
                    parent_university_slugs,
                    university_id_by_slug,
                )
                if unresolved_university_slugs and run.apply:
                    run.add_result(
                        "cycles",
                        CYCLE_FILE,
                        seed.row,
                        identifier,
                        "failed",
                        "FAILED",
                        "university slug(s) not available: "
                        + ", ".join(unresolved_university_slugs),
                    )
                    continue

            if new_parent:
                run.add_result(
                    "cycles",
                    CYCLE_FILE,
                    seed.row,
                    identifier,
                    "created",
                    "WOULD CREATE" if not run.apply else "CREATED",
                    "new opportunity",
                )
                continue

            assert opportunity_id is not None
            existing_cycle = db.scalar(
                select(FundingCycle).where(
                    FundingCycle.funding_opportunity_id == opportunity_id,
                    FundingCycle.cycle_name == seed.cycle_name,
                    FundingCycle.academic_year == seed.academic_year,
                )
            )
            if existing_cycle is None:
                if not run.apply:
                    run.add_result(
                        "cycles",
                        CYCLE_FILE,
                        seed.row,
                        identifier,
                        "created",
                        "WOULD CREATE",
                    )
                    continue
                create_cycle(
                    db,
                    admin,
                    opportunity_id,
                    FundingCycleCreate(
                        cycle_name=seed.cycle_name,
                        academic_year=seed.academic_year,
                        intake=seed.intake,
                        application_open_date=seed.application_open_date,
                        application_deadline=seed.application_deadline,
                        amount_min=seed.amount_min,
                        amount_max=seed.amount_max,
                        currency=seed.currency,
                        international_eligibility=seed.international_eligibility,
                        application_url=seed.application_url,
                        source_url=seed.source_url,
                        university_ids=resolved_university_ids or [],
                    ),
                )
                run.add_result(
                    "cycles",
                    CYCLE_FILE,
                    seed.row,
                    identifier,
                    "created",
                    "CREATED",
                )
                continue

            changes = _cycle_changes(
                db,
                existing_cycle,
                seed,
                resolved_university_ids,
            )
            if (
                unresolved_university_slugs
                and not run.apply
                and "university_ids" not in changes
            ):
                # A would-be-created university means the link set differs in the plan.
                changes["university_ids"] = sorted(set(resolved_university_ids or []))
            if not changes:
                run.add_result(
                    "cycles",
                    CYCLE_FILE,
                    seed.row,
                    identifier,
                    "unchanged",
                    "UNCHANGED",
                )
                continue
            if not run.apply:
                run.add_result(
                    "cycles",
                    CYCLE_FILE,
                    seed.row,
                    identifier,
                    "updated",
                    "WOULD UPDATE",
                    ", ".join(sorted(changes)),
                )
                continue
            update_cycle(
                db, admin, existing_cycle.id, FundingCycleUpdate(**changes)
            )
            run.add_result(
                "cycles",
                CYCLE_FILE,
                seed.row,
                identifier,
                "updated",
                "UPDATED",
                ", ".join(sorted(changes)),
            )
        except Exception as exc:  # noqa: BLE001 - per-row isolation
            db.rollback()
            run.add_result(
                "cycles",
                CYCLE_FILE,
                seed.row,
                identifier,
                "failed",
                "FAILED",
                str(exc),
            )


def _run_verify(
    db: Session,
    admin: User,
    validation: ValidationResult,
    run: SeedRun,
    opportunity_states: dict[str, _OpportunityState],
    *,
    today: date | None = None,
) -> None:
    reference_day = today or utcnow().date()
    for seed in validation.data.opportunities:
        identifier = seed.slug or "(blank)"
        issues = validation.issues_for(OPPORTUNITY_FILE, seed.row)
        state = opportunity_states.get(seed.slug)
        if issues or state is None or state.failed:
            run.add_result(
                "verify",
                OPPORTUNITY_FILE,
                seed.row,
                identifier,
                "skipped",
                "SKIPPED",
                "opportunity row failed validation or import",
            )
            continue
        if not seed.human_checked:
            run.add_result(
                "verify",
                OPPORTUNITY_FILE,
                seed.row,
                identifier,
                "skipped",
                "SKIPPED",
                "human_checked is not yes",
            )
            continue
        if seed.checked_on is None:
            run.add_result(
                "verify",
                OPPORTUNITY_FILE,
                seed.row,
                identifier,
                "skipped",
                "SKIPPED",
                "checked_on is missing",
            )
            continue
        age_days = (reference_day - seed.checked_on).days
        if age_days < 0:
            run.add_result(
                "verify",
                OPPORTUNITY_FILE,
                seed.row,
                identifier,
                "skipped",
                "SKIPPED",
                "checked_on is in the future",
            )
            continue
        if age_days > VERIFICATION_MAX_AGE_DAYS:
            run.add_result(
                "verify",
                OPPORTUNITY_FILE,
                seed.row,
                identifier,
                "skipped",
                "SKIPPED",
                f"checked_on is older than {VERIFICATION_MAX_AGE_DAYS} days",
            )
            continue
        if not seed.source_url:
            run.add_result(
                "verify",
                OPPORTUNITY_FILE,
                seed.row,
                identifier,
                "failed",
                "FAILED",
                "missing source_url",
            )
            continue

        notes = _verify_notes(seed.checked_on)
        try:
            if state.opportunity_id is not None:
                opportunity = db.get(FundingOpportunity, state.opportunity_id)
                if opportunity is None:
                    run.add_result(
                        "verify",
                        OPPORTUNITY_FILE,
                        seed.row,
                        identifier,
                        "failed",
                        "FAILED",
                        "opportunity not found",
                    )
                    continue
                latest = _latest_opportunity_history(db, opportunity.id)
                already_verified = (
                    opportunity.verification_status is VerificationStatus.VERIFIED
                    and opportunity.verified_at is not None
                    and latest is not None
                    and latest.verification_status is VerificationStatus.VERIFIED
                    and latest.verification_method is VerificationMethod.MANUAL
                    and latest.evidence_url == seed.source_url
                    and latest.notes == notes
                )
                if already_verified:
                    state.effective_verified = True
                    state.effective_verified_at = True
                    run.add_result(
                        "verify",
                        OPPORTUNITY_FILE,
                        seed.row,
                        identifier,
                        "unchanged",
                        "UNCHANGED",
                        "already verified by this seed batch",
                    )
                    continue
                if not run.apply:
                    state.effective_verified = True
                    state.effective_verified_at = True
                    run.add_result(
                        "verify",
                        OPPORTUNITY_FILE,
                        seed.row,
                        identifier,
                        "created",
                        "WOULD VERIFY",
                        f"evidence {seed.source_url}",
                    )
                    continue
                record_verification(
                    db,
                    admin,
                    "funding_opportunity",
                    opportunity.id,
                    VerificationStatus.VERIFIED,
                    VerificationMethod.MANUAL,
                    evidence_url=seed.source_url,
                    notes=notes,
                )
                state.effective_verified = True
                state.effective_verified_at = True
                run.add_result(
                    "verify",
                    OPPORTUNITY_FILE,
                    seed.row,
                    identifier,
                    "created",
                    "VERIFIED",
                    f"evidence {seed.source_url}",
                )
            else:
                # Dry run for an opportunity that would be created in this run.
                state.effective_verified = True
                state.effective_verified_at = True
                run.add_result(
                    "verify",
                    OPPORTUNITY_FILE,
                    seed.row,
                    identifier,
                    "created",
                    "WOULD VERIFY",
                    f"evidence {seed.source_url}",
                )
        except Exception as exc:  # noqa: BLE001 - per-row isolation
            db.rollback()
            run.add_result(
                "verify",
                OPPORTUNITY_FILE,
                seed.row,
                identifier,
                "failed",
                "FAILED",
                str(exc),
            )


def _run_publish(
    db: Session,
    admin: User,
    validation: ValidationResult,
    run: SeedRun,
    opportunity_states: dict[str, _OpportunityState],
) -> None:
    for seed in validation.data.opportunities:
        identifier = seed.slug or "(blank)"
        issues = validation.issues_for(OPPORTUNITY_FILE, seed.row)
        state = opportunity_states.get(seed.slug)
        if issues or state is None or state.failed:
            run.add_result(
                "publish",
                OPPORTUNITY_FILE,
                seed.row,
                identifier,
                "skipped",
                "SKIPPED",
                "blocked: opportunity row failed validation or import",
            )
            continue
        try:
            opportunity = (
                db.get(FundingOpportunity, state.opportunity_id)
                if state.opportunity_id is not None
                else None
            )
            verified = state.effective_verified or (
                opportunity is not None
                and opportunity.verification_status is VerificationStatus.VERIFIED
            )
            if not verified:
                run.add_result(
                    "publish",
                    OPPORTUNITY_FILE,
                    seed.row,
                    identifier,
                    "skipped",
                    "SKIPPED",
                    "blocked: verification_status is not verified",
                )
                continue

            if opportunity is not None and opportunity.status is OpportunityStatus.PUBLISHED:
                run.add_result(
                    "publish",
                    OPPORTUNITY_FILE,
                    seed.row,
                    identifier,
                    "unchanged",
                    "UNCHANGED",
                    "already published",
                )
                continue

            if not run.apply:
                verified_at = state.effective_verified_at or (
                    opportunity is not None and opportunity.verified_at is not None
                )
                if not verified_at:
                    run.add_result(
                        "publish",
                        OPPORTUNITY_FILE,
                        seed.row,
                        identifier,
                        "failed",
                        "BLOCKED",
                        "verified_at is required",
                    )
                    continue
                if not seed.source_url:
                    run.add_result(
                        "publish",
                        OPPORTUNITY_FILE,
                        seed.row,
                        identifier,
                        "failed",
                        "BLOCKED",
                        "source_url is required",
                    )
                    continue
                run.add_result(
                    "publish",
                    OPPORTUNITY_FILE,
                    seed.row,
                    identifier,
                    "updated",
                    "WOULD PUBLISH",
                )
                continue

            if opportunity is None:
                run.add_result(
                    "publish",
                    OPPORTUNITY_FILE,
                    seed.row,
                    identifier,
                    "failed",
                    "FAILED",
                    "opportunity not found",
                )
                continue
            publish_opportunity(db, admin, opportunity.id)
            run.add_result(
                "publish",
                OPPORTUNITY_FILE,
                seed.row,
                identifier,
                "updated",
                "PUBLISHED",
            )
        except ConflictError as exc:
            db.rollback()
            action = "BLOCKED" if exc.code == "publish_blocked" else "FAILED"
            run.add_result(
                "publish",
                OPPORTUNITY_FILE,
                seed.row,
                identifier,
                "failed",
                action,
                exc.message,
            )
        except Exception as exc:  # noqa: BLE001 - per-row isolation
            db.rollback()
            run.add_result(
                "publish",
                OPPORTUNITY_FILE,
                seed.row,
                identifier,
                "failed",
                "FAILED",
                str(exc),
            )


def run_seed(
    db: Session,
    *,
    directory: Path,
    admin: User,
    apply: bool,
    verify: bool,
    publish: bool,
    today: date | None = None,
) -> SeedRun:
    """Validate and optionally import a seed directory.

    Every write goes through the existing service functions. With ``apply=False``
    the run only computes and reports the plan.
    """
    validation = validate_seed_directory(db, directory)
    run = SeedRun(
        directory=directory,
        apply=apply,
        verify=verify,
        publish=publish,
        validation=validation,
        refused=is_template_path(directory),
    )
    if run.refused:
        return run

    university_id_by_slug = _run_universities(db, admin, validation, run)
    opportunity_states = _run_opportunities(db, admin, validation, run)
    _run_cycles(
        db,
        admin,
        validation,
        run,
        university_id_by_slug,
        opportunity_states,
    )
    if verify:
        _run_verify(
            db,
            admin,
            validation,
            run,
            opportunity_states,
            today=today,
        )
    if publish:
        _run_publish(db, admin, validation, run, opportunity_states)
    return run
