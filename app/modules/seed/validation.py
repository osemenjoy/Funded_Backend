"""Validate seed CSV files without writing to the database."""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import urlparse

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.funding.models import (
    FundingOpportunity,
    FundingType,
    InternationalEligibility,
)
from app.modules.universities.models import University
from app.modules.universities.schemas import CANADIAN_PROVINCE_CODES

UNIVERSITY_FILE = "universities.csv"
OPPORTUNITY_FILE = "opportunities.csv"
CYCLE_FILE = "cycles.csv"

UNIVERSITY_COLUMNS = [
    "slug",
    "name",
    "country",
    "province",
    "city",
    "website_url",
    "institution_type",
]
OPPORTUNITY_COLUMNS = [
    "slug",
    "title",
    "funding_type",
    "provider_name",
    "provider_type",
    "description",
    "funding_coverage",
    "official_url",
    "source_url",
    "international_eligibility",
    "eligible_degree_levels",
    "university_slugs",
    "checked_on",
    "human_checked",
]
CYCLE_COLUMNS = [
    "opportunity_slug",
    "cycle_name",
    "academic_year",
    "intake",
    "application_open_date",
    "application_deadline",
    "amount_min",
    "amount_max",
    "currency",
    "international_eligibility",
    "application_url",
    "source_url",
]

ALLOWED_FUNDING_TYPES = frozenset(
    funding_type.value
    for funding_type in FundingType
    if funding_type is not FundingType.SUPERVISOR_FUNDED_POSITION
)
_DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_TEMPLATES_DIR = Path(__file__).resolve().parents[3] / "seed" / "templates"


@dataclass(frozen=True)
class ValidationIssue:
    file: str
    row: int
    field: str | None
    message: str

    def format(self) -> str:
        location = f"{self.file} row {self.row}"
        if self.field:
            return f"{location} [{self.field}]: {self.message}"
        return f"{location}: {self.message}"


@dataclass
class UniversitySeed:
    row: int
    slug: str
    name: str
    country: str
    province: str | None
    city: str | None
    website_url: str | None
    institution_type: str | None


@dataclass
class OpportunitySeed:
    row: int
    slug: str
    title: str
    funding_type: FundingType
    provider_name: str | None
    provider_type: str | None
    description: str | None
    funding_coverage: str | None
    official_url: str | None
    source_url: str | None
    international_eligibility: InternationalEligibility
    eligible_degree_levels: list[str] | None
    university_slugs: list[str] = field(default_factory=list)
    checked_on: date | None = None
    human_checked: bool = False


@dataclass
class CycleSeed:
    row: int
    opportunity_slug: str
    cycle_name: str | None
    academic_year: str | None
    intake: str | None
    application_open_date: date | None
    application_deadline: date | None
    amount_min: Decimal | None
    amount_max: Decimal | None
    currency: str | None
    international_eligibility: InternationalEligibility
    application_url: str | None
    source_url: str | None


@dataclass
class SeedData:
    universities: list[UniversitySeed] = field(default_factory=list)
    opportunities: list[OpportunitySeed] = field(default_factory=list)
    cycles: list[CycleSeed] = field(default_factory=list)


@dataclass
class ValidationResult:
    directory: Path
    data: SeedData
    issues: list[ValidationIssue]

    @property
    def valid(self) -> bool:
        return not self.issues

    def issues_for(self, filename: str, row: int) -> list[ValidationIssue]:
        return [issue for issue in self.issues if issue.file == filename and issue.row == row]


def is_template_path(path: Path) -> bool:
    """Return True if path is seed/templates or anything underneath it."""
    resolved = path.resolve()
    repo_templates = _TEMPLATES_DIR.resolve()
    if resolved == repo_templates or repo_templates in resolved.parents:
        return True
    return resolved.name == "templates" and resolved.parent.name == "seed"


def is_valid_http_url(value: str) -> bool:
    if any(char.isspace() for char in value):
        return False
    parsed = urlparse(value)
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def _clean(value: str | None) -> str:
    return (value or "").strip()


def _optional(value: str | None) -> str | None:
    cleaned = _clean(value)
    return cleaned or None


def _parse_date(raw: str) -> date | None:
    if not _DATE_PATTERN.match(raw):
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError:
        return None


def _parse_decimal(raw: str) -> Decimal | None:
    try:
        value = Decimal(raw)
    except InvalidOperation:
        return None
    if not value.is_finite():
        return None
    return value


def _split_list(raw: str) -> list[str]:
    return [part.strip() for part in raw.split(";") if part.strip()]


def _parse_optional_date(
    row_data: dict[str, str],
    field_name: str,
    filename: str,
    row_number: int,
    issues: list[ValidationIssue],
) -> date | None:
    raw = _clean(row_data.get(field_name))
    if not raw:
        return None
    parsed_date = _parse_date(raw)
    if parsed_date is None:
        issues.append(
            ValidationIssue(
                filename,
                row_number,
                field_name,
                f"must be a valid date in YYYY-MM-DD format (got {raw!r})",
            )
        )
    return parsed_date


def _parse_optional_decimal(
    row_data: dict[str, str],
    field_name: str,
    filename: str,
    row_number: int,
    issues: list[ValidationIssue],
) -> Decimal | None:
    raw = _clean(row_data.get(field_name))
    if not raw:
        return None
    amount = _parse_decimal(raw)
    if amount is None:
        issues.append(
            ValidationIssue(
                filename,
                row_number,
                field_name,
                f"must be a valid number (got {raw!r})",
            )
        )
    return amount


def _require(
    row_data: dict[str, str],
    field_name: str,
    filename: str,
    row: int,
    issues: list[ValidationIssue],
) -> str:
    value = _clean(row_data.get(field_name))
    if not value:
        issues.append(
            ValidationIssue(filename, row, field_name, "missing required field")
        )
    return value


def _validate_optional_url(
    value: str | None,
    field_name: str,
    filename: str,
    row: int,
    issues: list[ValidationIssue],
) -> str | None:
    if value is None:
        return None
    if not is_valid_http_url(value):
        issues.append(
            ValidationIssue(
                filename,
                row,
                field_name,
                f"must be a valid http or https URL (got {value!r})",
            )
        )
    return value


def _validate_required_url(
    row_data: dict[str, str],
    field_name: str,
    filename: str,
    row: int,
    issues: list[ValidationIssue],
) -> str | None:
    value = _require(row_data, field_name, filename, row, issues)
    if not value:
        return None
    return _validate_optional_url(value, field_name, filename, row, issues)


def _validate_international_eligibility(
    raw_value: str | None,
    filename: str,
    row: int,
    issues: list[ValidationIssue],
) -> InternationalEligibility:
    raw = _clean(raw_value).lower()
    if not raw:
        return InternationalEligibility.UNKNOWN
    try:
        return InternationalEligibility(raw)
    except ValueError:
        issues.append(
            ValidationIssue(
                filename,
                row,
                "international_eligibility",
                f"international_eligibility must be yes, no, or unknown (got {raw_value!r})",
            )
        )
        return InternationalEligibility.UNKNOWN


def _validate_human_checked(
    row_data: dict[str, str],
    filename: str,
    row: int,
    issues: list[ValidationIssue],
) -> bool:
    raw = _require(row_data, "human_checked", filename, row, issues).lower()
    if not raw:
        return False
    if raw == "yes":
        return True
    if raw == "no":
        return False
    issues.append(
        ValidationIssue(
            filename,
            row,
            "human_checked",
            f"must be yes or no (got {row_data.get('human_checked')!r})",
        )
    )
    return False


def _check_example_slug(
    slug: str, field_name: str, filename: str, row: int, issues: list[ValidationIssue]
) -> None:
    if slug.lower().startswith("example-"):
        issues.append(
            ValidationIssue(
                filename,
                row,
                field_name,
                f"slug {slug!r} is refused: example- slugs are reserved for templates",
            )
        )


def _read_csv(
    directory: Path,
    filename: str,
    expected_columns: list[str],
    issues: list[ValidationIssue],
) -> list[tuple[int, dict[str, str]]] | None:
    path = directory / filename
    if not path.is_file():
        issues.append(ValidationIssue(filename, 1, None, f"missing seed file: {path}"))
        return None
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            issues.append(ValidationIssue(filename, 1, None, "missing header row"))
            return None
        missing_columns = [column for column in expected_columns if column not in reader.fieldnames]
        if missing_columns:
            issues.append(
                ValidationIssue(
                    filename,
                    1,
                    None,
                    f"missing required column(s): {', '.join(missing_columns)}",
                )
            )
            return None
        rows: list[tuple[int, dict[str, str]]] = []
        for row_data in reader:
            rows.append((reader.line_num, row_data))
        return rows


def _parse_universities(
    directory: Path, issues: list[ValidationIssue]
) -> list[UniversitySeed]:
    rows = _read_csv(directory, UNIVERSITY_FILE, UNIVERSITY_COLUMNS, issues)
    if rows is None:
        return []
    parsed: list[UniversitySeed] = []
    seen_slugs: dict[str, int] = {}
    for row_number, row_data in rows:
        slug = _require(row_data, "slug", UNIVERSITY_FILE, row_number, issues)
        if slug:
            _check_example_slug(slug, "slug", UNIVERSITY_FILE, row_number, issues)
            if slug in seen_slugs:
                issues.append(
                    ValidationIssue(
                        UNIVERSITY_FILE,
                        row_number,
                        "slug",
                        f"duplicate slug {slug!r} (first seen in row {seen_slugs[slug]})",
                    )
                )
            else:
                seen_slugs[slug] = row_number
        name = _require(row_data, "name", UNIVERSITY_FILE, row_number, issues)
        country_raw = _require(row_data, "country", UNIVERSITY_FILE, row_number, issues)
        province_raw = _optional(row_data.get("province"))
        country = country_raw
        province = province_raw
        if country_raw.lower() == "canada":
            country = "Canada"
            if not province_raw:
                issues.append(
                    ValidationIssue(
                        UNIVERSITY_FILE,
                        row_number,
                        "province",
                        "missing required province code for a Canadian university",
                    )
                )
                province = None
            elif province_raw.upper() not in CANADIAN_PROVINCE_CODES:
                issues.append(
                    ValidationIssue(
                        UNIVERSITY_FILE,
                        row_number,
                        "province",
                        f"must be a valid Canadian province or territory code "
                        f"({', '.join(sorted(CANADIAN_PROVINCE_CODES))}); "
                        f"got {province_raw!r}",
                    )
                )
                province = province_raw
            else:
                province = province_raw.upper()
        website_url = _validate_optional_url(
            _optional(row_data.get("website_url")),
            "website_url",
            UNIVERSITY_FILE,
            row_number,
            issues,
        )
        parsed.append(
            UniversitySeed(
                row=row_number,
                slug=slug,
                name=name,
                country=country,
                province=province,
                city=_optional(row_data.get("city")),
                website_url=website_url,
                institution_type=_optional(row_data.get("institution_type")),
            )
        )
    return parsed


def _parse_opportunities(
    directory: Path, issues: list[ValidationIssue]
) -> list[OpportunitySeed]:
    rows = _read_csv(directory, OPPORTUNITY_FILE, OPPORTUNITY_COLUMNS, issues)
    if rows is None:
        return []
    parsed: list[OpportunitySeed] = []
    seen_slugs: dict[str, int] = {}
    for row_number, row_data in rows:
        slug = _require(row_data, "slug", OPPORTUNITY_FILE, row_number, issues)
        if slug:
            _check_example_slug(slug, "slug", OPPORTUNITY_FILE, row_number, issues)
            if slug in seen_slugs:
                issues.append(
                    ValidationIssue(
                        OPPORTUNITY_FILE,
                        row_number,
                        "slug",
                        f"duplicate slug {slug!r} (first seen in row {seen_slugs[slug]})",
                    )
                )
            else:
                seen_slugs[slug] = row_number
        title = _require(row_data, "title", OPPORTUNITY_FILE, row_number, issues)
        funding_type_raw = _require(
            row_data, "funding_type", OPPORTUNITY_FILE, row_number, issues
        ).lower()
        funding_type = FundingType.SCHOLARSHIP
        if funding_type_raw:
            if funding_type_raw == FundingType.SUPERVISOR_FUNDED_POSITION.value:
                issues.append(
                    ValidationIssue(
                        OPPORTUNITY_FILE,
                        row_number,
                        "funding_type",
                        "supervisor_funded_position is rejected in this seed batch: it "
                        "requires at least one linked professor and seed files do not "
                        "provide professor links",
                    )
                )
            elif funding_type_raw not in ALLOWED_FUNDING_TYPES:
                issues.append(
                    ValidationIssue(
                        OPPORTUNITY_FILE,
                        row_number,
                        "funding_type",
                        f"must be one of {', '.join(sorted(ALLOWED_FUNDING_TYPES))} "
                        f"(got {funding_type_raw!r})",
                    )
                )
            else:
                funding_type = FundingType(funding_type_raw)

        provider_name = _require(
            row_data, "provider_name", OPPORTUNITY_FILE, row_number, issues
        )
        description = _require(
            row_data, "description", OPPORTUNITY_FILE, row_number, issues
        )
        official_url = _validate_required_url(
            row_data, "official_url", OPPORTUNITY_FILE, row_number, issues
        )
        source_url = _validate_required_url(
            row_data, "source_url", OPPORTUNITY_FILE, row_number, issues
        )
        international_eligibility = _validate_international_eligibility(
            row_data.get("international_eligibility"),
            OPPORTUNITY_FILE,
            row_number,
            issues,
        )
        degree_levels = _split_list(_clean(row_data.get("eligible_degree_levels")))
        university_slugs = _split_list(_clean(row_data.get("university_slugs")))
        human_checked = _validate_human_checked(row_data, OPPORTUNITY_FILE, row_number, issues)
        checked_on_raw = _clean(row_data.get("checked_on"))
        checked_on: date | None = None
        if checked_on_raw:
            checked_on = _parse_date(checked_on_raw)
            if checked_on is None:
                issues.append(
                    ValidationIssue(
                        OPPORTUNITY_FILE,
                        row_number,
                        "checked_on",
                        f"must be a valid date in YYYY-MM-DD format (got {checked_on_raw!r})",
                    )
                )
        elif human_checked:
            issues.append(
                ValidationIssue(
                    OPPORTUNITY_FILE,
                    row_number,
                    "checked_on",
                    "missing required checked_on when human_checked is yes",
                )
            )

        parsed.append(
            OpportunitySeed(
                row=row_number,
                slug=slug,
                title=title,
                funding_type=funding_type,
                provider_name=provider_name or None,
                provider_type=_optional(row_data.get("provider_type")),
                description=description or None,
                funding_coverage=_optional(row_data.get("funding_coverage")),
                official_url=official_url,
                source_url=source_url,
                international_eligibility=international_eligibility,
                eligible_degree_levels=degree_levels or None,
                university_slugs=university_slugs,
                checked_on=checked_on,
                human_checked=human_checked,
            )
        )
    return parsed


def _parse_cycles(directory: Path, issues: list[ValidationIssue]) -> list[CycleSeed]:
    rows = _read_csv(directory, CYCLE_FILE, CYCLE_COLUMNS, issues)
    if rows is None:
        return []
    parsed: list[CycleSeed] = []
    seen_keys: dict[tuple[str, str, str], int] = {}
    for row_number, row_data in rows:
        opportunity_slug = _require(
            row_data, "opportunity_slug", CYCLE_FILE, row_number, issues
        )
        if opportunity_slug:
            _check_example_slug(
                opportunity_slug, "opportunity_slug", CYCLE_FILE, row_number, issues
            )
        cycle_name = _require(row_data, "cycle_name", CYCLE_FILE, row_number, issues)
        academic_year = _require(row_data, "academic_year", CYCLE_FILE, row_number, issues)
        key = (opportunity_slug, cycle_name, academic_year)
        if opportunity_slug and cycle_name and academic_year:
            if key in seen_keys:
                issues.append(
                    ValidationIssue(
                        CYCLE_FILE,
                        row_number,
                        "opportunity_slug",
                        f"duplicate cycle ({opportunity_slug!r}, {cycle_name!r}, "
                        f"{academic_year!r}) (first seen in row {seen_keys[key]})",
                    )
                )
            else:
                seen_keys[key] = row_number

        open_date = _parse_optional_date(
            row_data, "application_open_date", CYCLE_FILE, row_number, issues
        )
        deadline = _parse_optional_date(
            row_data, "application_deadline", CYCLE_FILE, row_number, issues
        )
        if open_date is not None and deadline is not None and deadline < open_date:
            issues.append(
                ValidationIssue(
                    CYCLE_FILE,
                    row_number,
                    "application_deadline",
                    "application_deadline must not be before application_open_date",
                )
            )

        amount_min = _parse_optional_decimal(
            row_data, "amount_min", CYCLE_FILE, row_number, issues
        )
        amount_max = _parse_optional_decimal(
            row_data, "amount_max", CYCLE_FILE, row_number, issues
        )
        if amount_min is not None and amount_max is not None and amount_min > amount_max:
            issues.append(
                ValidationIssue(
                    CYCLE_FILE,
                    row_number,
                    "amount_min",
                    "amount_min must not be greater than amount_max",
                )
            )

        currency = _optional(row_data.get("currency"))
        if currency is not None:
            currency = currency.upper()
            if len(currency) > 3:
                issues.append(
                    ValidationIssue(
                        CYCLE_FILE,
                        row_number,
                        "currency",
                        f"must be a 3-letter currency code (got {currency!r})",
                    )
                )
        parsed.append(
            CycleSeed(
                row=row_number,
                opportunity_slug=opportunity_slug,
                cycle_name=cycle_name or None,
                academic_year=academic_year or None,
                intake=_optional(row_data.get("intake")),
                application_open_date=open_date,
                application_deadline=deadline,
                amount_min=amount_min,
                amount_max=amount_max,
                currency=currency,
                international_eligibility=_validate_international_eligibility(
                    row_data.get("international_eligibility"),
                    CYCLE_FILE,
                    row_number,
                    issues,
                ),
                application_url=_validate_optional_url(
                    _optional(row_data.get("application_url")),
                    "application_url",
                    CYCLE_FILE,
                    row_number,
                    issues,
                ),
                source_url=_validate_required_url(
                    row_data, "source_url", CYCLE_FILE, row_number, issues
                ),
            )
        )
    return parsed


def validate_seed_directory(db: Session, directory: Path) -> ValidationResult:
    """Validate seed CSVs. Never writes to the database."""
    issues: list[ValidationIssue] = []
    if is_template_path(directory):
        issues.append(
            ValidationIssue(
                str(directory),
                0,
                None,
                "refusing to import files under seed/templates/",
            )
        )
        return ValidationResult(directory=directory, data=SeedData(), issues=issues)
    if not directory.is_dir():
        issues.append(
            ValidationIssue(str(directory), 0, None, "seed directory does not exist")
        )
        return ValidationResult(directory=directory, data=SeedData(), issues=issues)

    universities = _parse_universities(directory, issues)
    opportunities = _parse_opportunities(directory, issues)
    cycles = _parse_cycles(directory, issues)

    file_university_slugs = {row.slug for row in universities if row.slug}
    db_university_slugs = set(db.scalars(select(University.slug)).all())
    known_university_slugs = file_university_slugs | db_university_slugs

    for opportunity in opportunities:
        for university_slug in opportunity.university_slugs:
            if university_slug not in known_university_slugs:
                issues.append(
                    ValidationIssue(
                        OPPORTUNITY_FILE,
                        opportunity.row,
                        "university_slugs",
                        f"university slug {university_slug!r} does not exist in "
                        "universities.csv or the database",
                    )
                )

    file_opportunity_slugs = {row.slug for row in opportunities if row.slug}
    db_opportunity_slugs = set(db.scalars(select(FundingOpportunity.slug)).all())
    known_opportunity_slugs = file_opportunity_slugs | db_opportunity_slugs

    for cycle in cycles:
        if cycle.opportunity_slug and cycle.opportunity_slug not in known_opportunity_slugs:
            issues.append(
                ValidationIssue(
                    CYCLE_FILE,
                    cycle.row,
                    "opportunity_slug",
                    f"opportunity slug {cycle.opportunity_slug!r} does not exist in "
                    "opportunities.csv or the database",
                )
            )

    return ValidationResult(
        directory=directory,
        data=SeedData(
            universities=universities,
            opportunities=opportunities,
            cycles=cycles,
        ),
        issues=issues,
    )
