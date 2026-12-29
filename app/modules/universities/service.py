import re
import uuid
from typing import Any

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import ConflictError, NotFoundError, ValidationError
from app.modules.admin.audit import create_changes, record_audit, snapshot_changes
from app.modules.auth.models import User
from app.modules.universities.models import University
from app.modules.universities.schemas import (
    CANADIAN_PROVINCE_CODES,
    UniversityCreate,
    UniversityUpdate,
)


def _slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return slug or "university"


def _validate_location(country: str, province: str | None) -> tuple[str, str | None]:
    country = country.strip()
    if country.lower() == "canada":
        if province is None or province.upper() not in CANADIAN_PROVINCE_CODES:
            raise ValidationError(
                "province must be a valid Canadian province or territory code "
                f"({', '.join(sorted(CANADIAN_PROVINCE_CODES))}) when country is Canada",
                code="invalid_province",
            )
        return country, province.upper()
    return country, province


def _slug_exists(
    db: Session, country: str, slug: str, *, exclude_id: uuid.UUID | None = None
) -> bool:
    query = select(University.id).where(University.country == country, University.slug == slug)
    if exclude_id is not None:
        query = query.where(University.id != exclude_id)
    return db.scalar(query) is not None


def _generate_unique_slug(db: Session, country: str, name: str) -> str:
    base = _slugify(name)
    candidate = base
    suffix = 2
    while _slug_exists(db, country, candidate):
        candidate = f"{base}-{suffix}"
        suffix += 1
    return candidate


def list_universities(
    db: Session,
    *,
    q: str | None,
    province: str | None,
    is_active: bool | None,
    limit: int,
    offset: int,
) -> tuple[list[University], int]:
    filters: list[ColumnElement[bool]] = []
    if q:
        filters.append(University.name.ilike(f"%{q}%"))
    if province:
        filters.append(func.lower(University.province) == province.lower())
    if is_active is not None:
        filters.append(University.is_active.is_(is_active))
    total = db.scalar(select(func.count()).select_from(University).where(*filters)) or 0
    items = list(
        db.scalars(
            select(University)
            .where(*filters)
            .order_by(University.name.asc(), University.id.asc())
            .limit(limit)
            .offset(offset)
        ).all()
    )
    return items, total


def get_university(db: Session, university_id: uuid.UUID) -> University:
    university = db.get(University, university_id)
    if university is None:
        raise NotFoundError("University not found")
    return university


def _commit_or_conflict(db: Session, message: str) -> None:
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError(message, code="integrity_error") from exc


def create_university(db: Session, admin: User, payload: UniversityCreate) -> University:
    country, province = _validate_location(payload.country, payload.province)
    if payload.slug is not None:
        if _slug_exists(db, country, payload.slug):
            raise ConflictError("A university with this country and slug already exists")
        slug = payload.slug
    else:
        slug = _generate_unique_slug(db, country, payload.name)

    university = University(
        name=payload.name.strip(),
        slug=slug,
        country=country,
        province=province,
        city=payload.city,
        website_url=payload.website_url,
        logo_url=payload.logo_url,
        description=payload.description,
        institution_type=payload.institution_type,
        is_active=True,
    )
    db.add(university)
    try:
        db.flush()
        record_audit(
            db,
            admin,
            "create",
            "university",
            university.id,
            create_changes(
                {
                    "name": university.name,
                    "slug": university.slug,
                    "country": university.country,
                    "province": university.province,
                    "city": university.city,
                    "website_url": university.website_url,
                    "logo_url": university.logo_url,
                    "description": university.description,
                    "institution_type": university.institution_type,
                    "is_active": university.is_active,
                }
            ),
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError("University conflicts with an existing record") from exc
    db.refresh(university)
    return university


def update_university(
    db: Session, admin: User, university_id: uuid.UUID, payload: UniversityUpdate
) -> University:
    university = get_university(db, university_id)
    updates: dict[str, Any] = payload.model_dump(exclude_unset=True)

    if "name" in updates and updates["name"] is not None:
        updates["name"] = updates["name"].strip()
    country = updates.get("country", university.country)
    province = updates.get("province", university.province)
    country, province = _validate_location(country, province)
    if "country" in updates:
        updates["country"] = country
    if "province" in updates:
        updates["province"] = province
    if "slug" in updates and updates["slug"] is not None:
        if _slug_exists(db, country, updates["slug"], exclude_id=university.id):
            raise ConflictError("A university with this country and slug already exists")
    # Avoid assigning None to non-nullable fields.
    for nullable_field in ("name", "slug", "country"):
        if nullable_field in updates and updates[nullable_field] is None:
            raise ValidationError(f"{nullable_field} cannot be null")

    changes = snapshot_changes(university, updates)
    record_audit(db, admin, "update", "university", university.id, changes or None)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError("University conflicts with an existing record") from exc
    db.refresh(university)
    return university


def set_university_active(
    db: Session, admin: User, university_id: uuid.UUID, *, is_active: bool
) -> University:
    university = get_university(db, university_id)
    action = "activate" if is_active else "deactivate"
    changes: dict[str, dict[str, Any]] = {}
    if university.is_active != is_active:
        changes["is_active"] = {"from": university.is_active, "to": is_active}
        university.is_active = is_active
    record_audit(db, admin, action, "university", university.id, changes or None)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError("University conflicts with an existing record") from exc
    db.refresh(university)
    return university
