import uuid

from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.modules.admin.models import AdminAuditLog

PROFS = "/api/v1/admin/professors"
UNIS = "/api/v1/admin/universities"
OPP = "/api/v1/admin/funding-opportunities"


def _create_professor(
    client: TestClient, headers: dict[str, str], **overrides: object
) -> dict[str, object]:
    data: dict[str, object] = {"full_name": f"Professor {uuid.uuid4().hex[:8]}"}
    data.update(overrides)
    response = client.post(PROFS, json=data, headers=headers)
    assert response.status_code == 201, response.text
    body: dict[str, object] = response.json()
    return body


def _create_university(client: TestClient, headers: dict[str, str], name: str | None = None) -> str:
    response = client.post(
        UNIS,
        json={
            "name": name or f"University {uuid.uuid4().hex[:8]}",
            "country": "Canada",
            "province": "ON",
        },
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


def _create_opportunity(
    client: TestClient,
    headers: dict[str, str],
    *,
    funding_type: str = "scholarship",
    professor_ids: list[str] | None = None,
    source_url: str | None = None,
) -> dict[str, object]:
    payload: dict[str, object] = {
        "title": f"Funding {uuid.uuid4().hex[:8]}",
        "funding_type": funding_type,
    }
    if professor_ids is not None:
        payload["professor_ids"] = professor_ids
    if source_url is not None:
        payload["source_url"] = source_url
    response = client.post(OPP, json=payload, headers=headers)
    assert response.status_code == 201, response.text
    body: dict[str, object] = response.json()
    return body


def _audit_count(db_session: Session, entity_id: str | None = None) -> int:
    query = select(func.count()).select_from(AdminAuditLog)
    if entity_id is not None:
        query = query.where(AdminAuditLog.entity_id == uuid.UUID(entity_id))
    return db_session.scalar(query) or 0


def test_professor_endpoints_require_admin(
    client: TestClient, non_admin_headers: dict[str, str]
) -> None:
    assert client.get(PROFS).status_code == 401
    assert client.get(PROFS, headers=non_admin_headers).status_code == 403
    assert client.post(PROFS, json={"full_name": "Ada"}).status_code == 401
    assert (
        client.post(PROFS, json={"full_name": "Ada"}, headers=non_admin_headers).status_code == 403
    )


def test_professor_crud_filters_pagination_and_audit(
    client: TestClient, admin_headers: dict[str, str], db_session: Session
) -> None:
    university_id = _create_university(client, admin_headers)
    ada = _create_professor(
        client,
        admin_headers,
        full_name="Ada Lovelace",
        email="ada@example.com",
        research_areas=["Machine Learning", "Algorithms"],
    )
    grace = _create_professor(
        client, admin_headers, full_name="Grace Hopper", research_areas=["Compilers"]
    )
    ada_id = str(ada["id"])
    grace_id = str(grace["id"])
    assert ada["recruitment_status"] == "unknown"
    assert ada["recruitment_verified_at"] is None
    assert ada["verification_status"] == "unverified"

    aff = client.post(
        f"{PROFS}/{ada_id}/affiliations",
        json={"university_id": university_id, "is_primary": True},
        headers=admin_headers,
    )
    assert aff.status_code == 201

    detail = client.get(f"{PROFS}/{ada_id}", headers=admin_headers).json()
    assert {area["name"] for area in detail["research_areas"]} == {"Machine Learning", "Algorithms"}
    assert len(detail["affiliations"]) == 1
    assert detail["advertised_positions"] == []

    all_items = client.get(PROFS, headers=admin_headers).json()
    assert all_items["total"] == 2
    assert all_items["limit"] == 25
    assert [item["full_name"] for item in all_items["items"]] == [
        "Ada Lovelace",
        "Grace Hopper",
    ]

    filtered_q = client.get(PROFS, params={"q": "ada"}, headers=admin_headers).json()
    assert filtered_q["total"] == 1
    filtered_uni = client.get(
        PROFS, params={"university_id": university_id}, headers=admin_headers
    ).json()
    assert [item["id"] for item in filtered_uni["items"]] == [ada_id]
    filtered_area = client.get(
        PROFS, params={"research_area": "machine learning"}, headers=admin_headers
    ).json()
    assert [item["id"] for item in filtered_area["items"]] == [ada_id]
    filtered_status = client.get(
        PROFS, params={"recruitment_status": "unknown"}, headers=admin_headers
    ).json()
    assert filtered_status["total"] == 2
    filtered_verification = client.get(
        PROFS, params={"verification_status": "unverified"}, headers=admin_headers
    ).json()
    assert filtered_verification["total"] == 2
    page = client.get(PROFS, params={"limit": 1, "offset": 1}, headers=admin_headers).json()
    assert len(page["items"]) == 1
    assert page["items"][0]["id"] == grace_id
    assert client.get(PROFS, params={"limit": 101}, headers=admin_headers).status_code == 422

    unknown = uuid.uuid4()
    assert client.get(f"{PROFS}/{unknown}", headers=admin_headers).status_code == 404
    assert (
        client.patch(
            f"{PROFS}/{unknown}", json={"email": "x@example.com"}, headers=admin_headers
        ).status_code
        == 404
    )

    patched = client.patch(
        f"{PROFS}/{ada_id}", json={"biography": "Mathematician"}, headers=admin_headers
    )
    assert patched.status_code == 200
    assert patched.json()["biography"] == "Mathematician"

    db_session.expire_all()
    audits = list(
        db_session.scalars(
            select(AdminAuditLog)
            .where(AdminAuditLog.entity_id == uuid.UUID(ada_id))
            .order_by(AdminAuditLog.created_at.asc())
        ).all()
    )
    assert [row.action for row in audits] == ["create", "add_affiliation", "update"]
    assert audits[2].changes == {"biography": {"from": None, "to": "Mathematician"}}


def test_professor_validation_and_verification_fields_rejected(
    client: TestClient, admin_headers: dict[str, str], db_session: Session
) -> None:
    before = _audit_count(db_session)
    empty_name = client.post(PROFS, json={"full_name": ""}, headers=admin_headers)
    assert empty_name.status_code == 422

    verification_create = client.post(
        PROFS,
        json={
            "full_name": "Someone",
            "verification_status": "verified",
            "verified_at": "2026-01-01T00:00:00Z",
        },
        headers=admin_headers,
    )
    assert verification_create.status_code == 422
    assert _audit_count(db_session) == before

    professor = _create_professor(client, admin_headers)
    prof_id = str(professor["id"])
    verification_update = client.patch(
        f"{PROFS}/{prof_id}",
        json={"verification_status": "verified"},
        headers=admin_headers,
    )
    assert verification_update.status_code == 422

    blank_area = client.patch(
        f"{PROFS}/{prof_id}", json={"research_areas": ["  "]}, headers=admin_headers
    )
    assert blank_area.status_code == 422
    assert client.delete(f"{PROFS}/{prof_id}", headers=admin_headers).status_code == 405


def test_research_areas_replace_semantics(
    client: TestClient, admin_headers: dict[str, str], db_session: Session
) -> None:
    professor = _create_professor(client, admin_headers, research_areas=["Machine Learning", "AI"])
    prof_id = str(professor["id"])

    first = client.get(f"{PROFS}/{prof_id}", headers=admin_headers).json()
    assert {item["name"] for item in first["research_areas"]} == {"Machine Learning", "AI"}

    replaced = client.patch(
        f"{PROFS}/{prof_id}",
        json={"research_areas": ["AI", "New Area"]},
        headers=admin_headers,
    )
    assert replaced.status_code == 200
    detail = client.get(f"{PROFS}/{prof_id}", headers=admin_headers).json()
    assert {item["name"] for item in detail["research_areas"]} == {"AI", "New Area"}

    db_session.expire_all()
    update_audit = db_session.scalar(
        select(AdminAuditLog).where(
            AdminAuditLog.entity_id == uuid.UUID(prof_id),
            AdminAuditLog.action == "update",
        )
    )
    assert update_audit is not None
    assert update_audit.changes == {
        "research_areas": {
            "from": ["AI", "Machine Learning"],
            "to": ["AI", "New Area"],
        }
    }


def test_affiliations_add_update_remove_and_primary_rules(
    client: TestClient, admin_headers: dict[str, str], db_session: Session
) -> None:
    professor = _create_professor(client, admin_headers)
    prof_id = str(professor["id"])
    uni_one = _create_university(client, admin_headers, "Affiliation One")
    uni_two = _create_university(client, admin_headers, "Affiliation Two")
    unknown = str(uuid.uuid4())

    assert (
        client.post(
            f"{PROFS}/{prof_id}/affiliations",
            json={"university_id": unknown},
            headers=admin_headers,
        ).status_code
        == 404
    )
    bad_dates = client.post(
        f"{PROFS}/{prof_id}/affiliations",
        json={
            "university_id": uni_one,
            "start_date": "2025-06-01",
            "end_date": "2025-01-01",
        },
        headers=admin_headers,
    )
    assert bad_dates.status_code == 422

    first = client.post(
        f"{PROFS}/{prof_id}/affiliations",
        json={"university_id": uni_one, "is_primary": True, "start_date": "2024-01-01"},
        headers=admin_headers,
    )
    assert first.status_code == 201
    aff_one_id = str(first.json()["id"])

    duplicate = client.post(
        f"{PROFS}/{prof_id}/affiliations",
        json={"university_id": uni_one},
        headers=admin_headers,
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "duplicate_affiliation"

    second_primary = client.post(
        f"{PROFS}/{prof_id}/affiliations",
        json={"university_id": uni_two, "is_primary": True},
        headers=admin_headers,
    )
    assert second_primary.status_code == 409
    assert second_primary.json()["error"]["code"] == "primary_affiliation_conflict"

    second = client.post(
        f"{PROFS}/{prof_id}/affiliations",
        json={"university_id": uni_two, "is_primary": False},
        headers=admin_headers,
    )
    assert second.status_code == 201
    aff_two_id = str(second.json()["id"])

    promote_primary = client.patch(
        f"{PROFS}/{prof_id}/affiliations/{aff_two_id}",
        json={"is_primary": True},
        headers=admin_headers,
    )
    assert promote_primary.status_code == 409

    updated = client.patch(
        f"{PROFS}/{prof_id}/affiliations/{aff_one_id}",
        json={"department": "Computer Science"},
        headers=admin_headers,
    )
    assert updated.status_code == 200
    assert updated.json()["department"] == "Computer Science"

    bad_update_dates = client.patch(
        f"{PROFS}/{prof_id}/affiliations/{aff_one_id}",
        json={"end_date": "2023-01-01"},
        headers=admin_headers,
    )
    assert bad_update_dates.status_code == 422

    removed = client.delete(f"{PROFS}/{prof_id}/affiliations/{aff_two_id}", headers=admin_headers)
    assert removed.status_code == 204
    assert (
        client.delete(
            f"{PROFS}/{prof_id}/affiliations/{aff_two_id}", headers=admin_headers
        ).status_code
        == 404
    )

    detail = client.get(f"{PROFS}/{prof_id}", headers=admin_headers).json()
    assert [item["id"] for item in detail["affiliations"]] == [aff_one_id]

    db_session.expire_all()
    actions = list(
        db_session.scalars(
            select(AdminAuditLog.action)
            .where(AdminAuditLog.entity_id == uuid.UUID(prof_id))
            .order_by(AdminAuditLog.created_at.asc())
        ).all()
    )
    assert actions.count("add_affiliation") == 2
    assert "update_affiliation" in actions
    assert "remove_affiliation" in actions


def test_positions_link_unlink_and_recruitment_status_rules(
    client: TestClient, admin_headers: dict[str, str], db_session: Session
) -> None:
    primary_prof = _create_professor(client, admin_headers)
    secondary_prof = _create_professor(client, admin_headers)
    primary_id = str(primary_prof["id"])
    secondary_id = str(secondary_prof["id"])

    supervisor_no_source = _create_opportunity(
        client,
        admin_headers,
        funding_type="supervisor_funded_position",
        professor_ids=[primary_id],
    )
    supervisor_with_source = _create_opportunity(
        client,
        admin_headers,
        funding_type="supervisor_funded_position",
        professor_ids=[primary_id],
        source_url="https://example.com/position",
    )
    scholarship = _create_opportunity(client, admin_headers)
    no_source_id = str(supervisor_no_source["id"])
    with_source_id = str(supervisor_with_source["id"])
    scholarship_id = str(scholarship["id"])

    explicit_without_link = client.patch(
        f"{PROFS}/{secondary_id}",
        json={"recruitment_status": "explicitly_recruiting"},
        headers=admin_headers,
    )
    assert explicit_without_link.status_code == 422
    assert explicit_without_link.json()["error"]["code"] == "recruitment_requirement_not_met"

    # Linked but no source_url is still not enough.
    link_no_source = client.post(
        f"{PROFS}/{secondary_id}/positions/{no_source_id}", headers=admin_headers
    )
    assert link_no_source.status_code == 200
    assert [p["id"] for p in link_no_source.json()["advertised_positions"]] == [no_source_id]
    still_rejected = client.patch(
        f"{PROFS}/{secondary_id}",
        json={"recruitment_status": "explicitly_recruiting"},
        headers=admin_headers,
    )
    assert still_rejected.status_code == 422
    unlink_no_source = client.delete(
        f"{PROFS}/{secondary_id}/positions/{no_source_id}", headers=admin_headers
    )
    assert unlink_no_source.status_code == 200
    assert unlink_no_source.json()["advertised_positions"] == []

    # Non-supervisor opportunities cannot be linked.
    bad_type = client.post(
        f"{PROFS}/{secondary_id}/positions/{scholarship_id}", headers=admin_headers
    )
    assert bad_type.status_code == 422
    assert (
        client.post(
            f"{PROFS}/{secondary_id}/positions/{uuid.uuid4()}", headers=admin_headers
        ).status_code
        == 404
    )
    assert (
        client.post(
            f"{PROFS}/{uuid.uuid4()}/positions/{scholarship_id}", headers=admin_headers
        ).status_code
        == 404
    )

    linked = client.post(
        f"{PROFS}/{secondary_id}/positions/{with_source_id}", headers=admin_headers
    )
    assert linked.status_code == 200
    duplicate_link = client.post(
        f"{PROFS}/{secondary_id}/positions/{with_source_id}", headers=admin_headers
    )
    assert duplicate_link.status_code == 409

    explicit = client.patch(
        f"{PROFS}/{secondary_id}",
        json={"recruitment_status": "explicitly_recruiting"},
        headers=admin_headers,
    )
    assert explicit.status_code == 200
    assert explicit.json()["recruitment_status"] == "explicitly_recruiting"
    assert explicit.json()["recruitment_verified_at"] is not None
    first_verified_at = explicit.json()["recruitment_verified_at"]

    unlinked = client.delete(
        f"{PROFS}/{secondary_id}/positions/{with_source_id}", headers=admin_headers
    )
    assert unlinked.status_code == 200
    assert unlinked.json()["recruitment_status"] == "unknown"
    assert unlinked.json()["recruitment_verified_at"] != first_verified_at

    missing_unlink = client.delete(
        f"{PROFS}/{secondary_id}/positions/{with_source_id}", headers=admin_headers
    )
    assert missing_unlink.status_code == 404

    db_session.expire_all()
    audits = list(
        db_session.scalars(
            select(AdminAuditLog)
            .where(AdminAuditLog.entity_id == uuid.UUID(secondary_id))
            .order_by(AdminAuditLog.created_at.asc())
        ).all()
    )
    actions = [row.action for row in audits]
    assert actions.count("link_position") == 2
    assert actions.count("unlink_position") == 2
    assert actions.count("update") == 1
    last_audit = audits[-1]
    assert last_audit.action == "unlink_position"
    assert last_audit.changes is not None
    assert last_audit.changes["recruitment_status"] == {
        "from": "explicitly_recruiting",
        "to": "unknown",
    }


def test_integrity_error_maps_to_409_and_rolls_back_audit(
    client: TestClient, admin_headers: dict[str, str], db_session: Session
) -> None:
    first = _create_professor(client, admin_headers, openalex_id="W-UNIQUE-1")
    second = _create_professor(client, admin_headers, openalex_id="W-UNIQUE-2")
    second_id = str(second["id"])
    before = _audit_count(db_session, second_id)

    response = client.patch(
        f"{PROFS}/{second_id}",
        json={"openalex_id": first["openalex_id"]},
        headers=admin_headers,
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "integrity_error"
    assert _audit_count(db_session, second_id) == before

    db_session.expire_all()
    unchanged = client.get(f"{PROFS}/{second_id}", headers=admin_headers).json()
    assert unchanged["openalex_id"] == "W-UNIQUE-2"
