import uuid

from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.modules.admin.models import AdminAuditLog
from app.modules.funding.models import FundingOpportunityProfessor

OPP = "/api/v1/admin/funding-opportunities"
CYCLES = "/api/v1/admin/funding-cycles"
UNIS = "/api/v1/admin/universities"
PROFS = "/api/v1/admin/professors"
VERIFICATIONS = "/api/v1/admin/verifications"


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


def _create_professor(client: TestClient, headers: dict[str, str]) -> str:
    response = client.post(
        PROFS,
        json={"full_name": f"Professor {uuid.uuid4().hex[:8]}"},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


def _opportunity_payload(**overrides: object) -> dict[str, object]:
    data: dict[str, object] = {
        "title": f"Funding {uuid.uuid4().hex[:8]}",
        "funding_type": "scholarship",
    }
    data.update(overrides)
    return data


def _create_opportunity(
    client: TestClient, headers: dict[str, str], **overrides: object
) -> dict[str, object]:
    response = client.post(OPP, json=_opportunity_payload(**overrides), headers=headers)
    assert response.status_code == 201, response.text
    body: dict[str, object] = response.json()
    return body


def _create_cycle(
    client: TestClient, headers: dict[str, str], opportunity_id: str, **overrides: object
) -> dict[str, object]:
    data: dict[str, object] = {
        "cycle_name": "Fall",
        "academic_year": "2025/2026",
        "university_ids": [],
    }
    data.update(overrides)
    response = client.post(f"{OPP}/{opportunity_id}/cycles", json=data, headers=headers)
    assert response.status_code == 201, response.text
    body: dict[str, object] = response.json()
    return body


def _audit_count(db_session: Session, entity_id: str | None = None) -> int:
    query = select(func.count()).select_from(AdminAuditLog)
    if entity_id is not None:
        query = query.where(AdminAuditLog.entity_id == uuid.UUID(entity_id))
    return db_session.scalar(query) or 0


def test_funding_endpoints_require_admin(
    client: TestClient, non_admin_headers: dict[str, str]
) -> None:
    assert client.get(OPP).status_code == 401
    assert client.get(OPP, headers=non_admin_headers).status_code == 403
    assert client.post(OPP, json=_opportunity_payload()).status_code == 401
    assert (
        client.post(OPP, json=_opportunity_payload(), headers=non_admin_headers).status_code == 403
    )


def test_opportunity_crud_defaults_filters_and_audit(
    client: TestClient, admin_headers: dict[str, str], db_session: Session
) -> None:
    created = _create_opportunity(
        client, admin_headers, title="Canada Graduate Scholarship", provider_name="NSERC"
    )
    opp_id = str(created["id"])
    assert created["status"] == "draft"
    assert created["verification_status"] == "unverified"
    assert created["international_eligibility"] == "unknown"
    assert created["slug"] == "canada-graduate-scholarship"

    explicit_yes = _create_opportunity(
        client,
        admin_headers,
        title="Explicit Yes Scholarship",
        international_eligibility="yes",
        funding_type="grant",
    )
    assert explicit_yes["international_eligibility"] == "yes"

    second = _create_opportunity(
        client, admin_headers, title="Other Bursary", funding_type="bursary"
    )
    assert second["status"] == "draft"

    listing = client.get(OPP, headers=admin_headers).json()
    assert listing["total"] == 3
    assert listing["limit"] == 25

    filtered = client.get(
        OPP,
        params={
            "q": "canada",
            "funding_type": "scholarship",
            "status": "draft",
            "verification_status": "unverified",
            "international_eligibility": "unknown",
        },
        headers=admin_headers,
    ).json()
    assert filtered["total"] == 1
    assert filtered["items"][0]["id"] == opp_id

    page = client.get(OPP, params={"limit": 1, "offset": 1}, headers=admin_headers).json()
    assert page["total"] == 3
    assert len(page["items"]) == 1
    assert client.get(OPP, params={"limit": 101}, headers=admin_headers).status_code == 422

    unknown = uuid.uuid4()
    assert client.get(f"{OPP}/{unknown}", headers=admin_headers).status_code == 404
    assert (
        client.patch(f"{OPP}/{unknown}", json={"title": "X"}, headers=admin_headers).status_code
        == 404
    )
    assert client.post(f"{OPP}/{unknown}/publish", headers=admin_headers).status_code == 404
    assert client.post(f"{OPP}/{unknown}/archive", headers=admin_headers).status_code == 404

    patched = client.patch(
        f"{OPP}/{opp_id}",
        json={"description": "Updated description", "international_eligibility": "yes"},
        headers=admin_headers,
    )
    assert patched.status_code == 200
    assert patched.json()["description"] == "Updated description"
    assert patched.json()["international_eligibility"] == "yes"

    archived = client.post(f"{OPP}/{opp_id}/archive", headers=admin_headers)
    assert archived.status_code == 200
    assert archived.json()["status"] == "archived"

    db_session.expire_all()
    audits = list(
        db_session.scalars(
            select(AdminAuditLog)
            .where(AdminAuditLog.entity_id == uuid.UUID(opp_id))
            .order_by(AdminAuditLog.created_at.asc())
        ).all()
    )
    assert [row.action for row in audits] == ["create", "update", "archive"]
    assert audits[1].changes == {
        "description": {"from": None, "to": "Updated description"},
        "international_eligibility": {"from": "unknown", "to": "yes"},
    }
    assert audits[2].changes == {"status": {"from": "draft", "to": "archived"}}


def test_opportunity_rejects_verification_and_status_fields(
    client: TestClient, admin_headers: dict[str, str], db_session: Session
) -> None:
    before = _audit_count(db_session)
    for field, value in [
        ("verification_status", "verified"),
        ("verified_at", "2026-01-01T00:00:00Z"),
        ("status", "published"),
    ]:
        response = client.post(
            OPP,
            json=_opportunity_payload(**{field: value}),
            headers=admin_headers,
        )
        assert response.status_code == 422
    assert _audit_count(db_session) == before

    created = _create_opportunity(client, admin_headers)
    for field, value in [
        ("verification_status", "verified"),
        ("verified_at", "2026-01-01T00:00:00Z"),
    ]:
        response = client.patch(
            f"{OPP}/{created['id']}",
            json={field: value},
            headers=admin_headers,
        )
        assert response.status_code == 422


def test_opportunity_duplicate_slug_conflict(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    _create_opportunity(client, admin_headers, slug="same-slug")
    response = client.post(OPP, json=_opportunity_payload(slug="same-slug"), headers=admin_headers)
    assert response.status_code == 409


def test_supervisor_funded_position_rules(
    client: TestClient, admin_headers: dict[str, str], db_session: Session
) -> None:
    professor_id = _create_professor(client, admin_headers)
    before = _audit_count(db_session)

    missing_professor = client.post(
        OPP,
        json=_opportunity_payload(funding_type="supervisor_funded_position"),
        headers=admin_headers,
    )
    assert missing_professor.status_code == 422
    assert missing_professor.json()["error"]["code"] == "professor_required"

    non_supervisor_with_professor = client.post(
        OPP,
        json=_opportunity_payload(funding_type="scholarship", professor_ids=[professor_id]),
        headers=admin_headers,
    )
    assert non_supervisor_with_professor.status_code == 422
    assert non_supervisor_with_professor.json()["error"]["code"] == "invalid_professor_link"

    unknown_professor = client.post(
        OPP,
        json=_opportunity_payload(
            funding_type="supervisor_funded_position",
            professor_ids=[str(uuid.uuid4())],
        ),
        headers=admin_headers,
    )
    assert unknown_professor.status_code == 422
    assert _audit_count(db_session) == before

    created = _create_opportunity(
        client,
        admin_headers,
        funding_type="supervisor_funded_position",
        professor_ids=[professor_id],
    )
    opp_id = str(created["id"])

    detail = client.get(f"{OPP}/{opp_id}", headers=admin_headers).json()
    assert [item["id"] for item in detail["professors"]] == [professor_id]

    remove_last = client.patch(f"{OPP}/{opp_id}", json={"professor_ids": []}, headers=admin_headers)
    assert remove_last.status_code == 409
    assert remove_last.json()["error"]["code"] == "last_professor"

    non_supervisor = _create_opportunity(client, admin_headers)
    link_on_non_supervisor = client.patch(
        f"{OPP}/{non_supervisor['id']}",
        json={"professor_ids": [professor_id]},
        headers=admin_headers,
    )
    assert link_on_non_supervisor.status_code == 422

    change_type_without_professors = client.patch(
        f"{OPP}/{non_supervisor['id']}",
        json={"funding_type": "supervisor_funded_position"},
        headers=admin_headers,
    )
    assert change_type_without_professors.status_code == 422

    delete_response = client.delete(f"{OPP}/{opp_id}", headers=admin_headers)
    assert delete_response.status_code == 405


def test_opportunity_detail_includes_cycles_universities_professors(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    professor_id = _create_professor(client, admin_headers)
    university_id = _create_university(client, admin_headers)
    opportunity = _create_opportunity(
        client,
        admin_headers,
        funding_type="supervisor_funded_position",
        professor_ids=[professor_id],
    )
    opp_id = str(opportunity["id"])
    cycle = _create_cycle(
        client, admin_headers, opp_id, cycle_name="Fall 2026", university_ids=[university_id]
    )
    assert cycle["university_ids"] == [university_id]

    detail = client.get(f"{OPP}/{opp_id}", headers=admin_headers).json()
    assert len(detail["cycles"]) == 1
    assert detail["cycles"][0]["id"] == cycle["id"]
    assert [item["id"] for item in detail["universities"]] == [university_id]
    assert [item["id"] for item in detail["professors"]] == [professor_id]


def _verify_opportunity(client: TestClient, admin_headers: dict[str, str], opp_id: str) -> None:
    response = client.post(
        VERIFICATIONS,
        json={
            "target_type": "funding_opportunity",
            "target_id": opp_id,
            "status": "verified",
            "evidence_url": "https://example.com/evidence",
        },
        headers=admin_headers,
    )
    assert response.status_code == 201, response.text


def test_publish_requires_source_url_verified_at_and_verified_status(
    client: TestClient, admin_headers: dict[str, str], db_session: Session
) -> None:
    opportunity = _create_opportunity(client, admin_headers)
    opp_id = str(opportunity["id"])
    before = _audit_count(db_session, opp_id)

    missing_all = client.post(f"{OPP}/{opp_id}/publish", headers=admin_headers)
    assert missing_all.status_code == 409
    error = missing_all.json()["error"]
    assert error["code"] == "publish_blocked"
    assert "verification_status" in error["message"]
    assert "source_url" in error["message"]
    assert "verified_at" in error["message"]
    assert set(error["details"]["missing_fields"]) == {
        "verification_status",
        "verified_at",
        "source_url",
    }
    assert _audit_count(db_session, opp_id) == before

    client.patch(
        f"{OPP}/{opp_id}", json={"source_url": "https://example.com"}, headers=admin_headers
    )
    before = _audit_count(db_session, opp_id)
    still_unverified = client.post(f"{OPP}/{opp_id}/publish", headers=admin_headers)
    assert still_unverified.status_code == 409
    assert set(still_unverified.json()["error"]["details"]["missing_fields"]) == {
        "verification_status",
        "verified_at",
    }
    assert _audit_count(db_session, opp_id) == before

    _verify_opportunity(client, admin_headers, opp_id)
    published = client.post(f"{OPP}/{opp_id}/publish", headers=admin_headers)
    assert published.status_code == 200
    assert published.json()["status"] == "published"

    db_session.expire_all()
    last_audit = db_session.scalar(
        select(AdminAuditLog)
        .where(
            AdminAuditLog.entity_id == uuid.UUID(opp_id),
            AdminAuditLog.action == "publish",
        )
        .order_by(AdminAuditLog.created_at.desc())
    )
    assert last_audit is not None
    assert last_audit.changes == {"status": {"from": "draft", "to": "published"}}


def test_publish_supervisor_requires_linked_professor(
    client: TestClient, admin_headers: dict[str, str], db_session: Session
) -> None:
    professor_id = _create_professor(client, admin_headers)
    opportunity = _create_opportunity(
        client,
        admin_headers,
        funding_type="supervisor_funded_position",
        professor_ids=[professor_id],
        source_url="https://example.com",
    )
    opp_id = str(opportunity["id"])
    _verify_opportunity(client, admin_headers, opp_id)
    db_session.expire_all()
    db_session.execute(
        delete(FundingOpportunityProfessor).where(
            FundingOpportunityProfessor.funding_opportunity_id == uuid.UUID(opp_id)
        )
    )
    db_session.commit()

    response = client.post(f"{OPP}/{opp_id}/publish", headers=admin_headers)
    assert response.status_code == 409
    assert "professor" in response.json()["error"]["message"]


def test_cycle_create_duplicate_null_year_and_validation(
    client: TestClient, admin_headers: dict[str, str], db_session: Session
) -> None:
    opportunity = _create_opportunity(client, admin_headers)
    opp_id = str(opportunity["id"])
    university_id = _create_university(client, admin_headers)

    created = _create_cycle(client, admin_headers, opp_id, university_ids=[university_id])
    assert created["status"] == "unknown"
    assert created["verification_status"] == "unverified"
    assert created["international_eligibility"] == "unknown"
    assert created["university_ids"] == [university_id]

    before = _audit_count(db_session, str(created["id"]))
    duplicate = client.post(
        f"{OPP}/{opp_id}/cycles",
        json={"cycle_name": "Fall", "academic_year": "2025/2026"},
        headers=admin_headers,
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "duplicate_cycle"
    assert _audit_count(db_session, str(created["id"])) == before

    _create_cycle(client, admin_headers, opp_id, cycle_name="NullYear", academic_year=None)
    null_duplicate = client.post(
        f"{OPP}/{opp_id}/cycles",
        json={"cycle_name": "NullYear", "academic_year": None},
        headers=admin_headers,
    )
    assert null_duplicate.status_code == 409

    bad_dates = client.post(
        f"{OPP}/{opp_id}/cycles",
        json={
            "cycle_name": "Bad Dates",
            "academic_year": "2027",
            "application_open_date": "2026-09-01",
            "application_deadline": "2026-08-01",
        },
        headers=admin_headers,
    )
    assert bad_dates.status_code == 422

    bad_amount = client.post(
        f"{OPP}/{opp_id}/cycles",
        json={
            "cycle_name": "Bad Amount",
            "academic_year": "2028",
            "amount_min": "5000",
            "amount_max": "1000",
        },
        headers=admin_headers,
    )
    assert bad_amount.status_code == 422


def test_cycle_patch_replace_universities_and_close(
    client: TestClient, admin_headers: dict[str, str], db_session: Session
) -> None:
    opportunity = _create_opportunity(client, admin_headers)
    opp_id = str(opportunity["id"])
    uni_one = _create_university(client, admin_headers, "Cycle University One")
    uni_two = _create_university(client, admin_headers, "Cycle University Two")
    cycle = _create_cycle(
        client,
        admin_headers,
        opp_id,
        cycle_name="Editable",
        academic_year="2026/2027",
        application_open_date="2026-01-01",
        application_deadline="2026-02-01",
        amount_min="1000",
        amount_max="5000",
        university_ids=[uni_one, uni_two],
    )
    cycle_id = str(cycle["id"])

    patched = client.patch(
        f"{CYCLES}/{cycle_id}",
        json={"university_ids": [uni_two], "amount_max": "6000"},
        headers=admin_headers,
    )
    assert patched.status_code == 200
    assert patched.json()["university_ids"] == [uni_two]
    assert patched.json()["amount_max"] == "6000.00"

    bad_deadline = client.patch(
        f"{CYCLES}/{cycle_id}",
        json={"application_deadline": "2025-12-01"},
        headers=admin_headers,
    )
    assert bad_deadline.status_code == 422
    bad_amount = client.patch(
        f"{CYCLES}/{cycle_id}",
        json={"amount_min": "10000"},
        headers=admin_headers,
    )
    assert bad_amount.status_code == 422

    listed = client.get(f"{OPP}/{opp_id}/cycles", headers=admin_headers).json()
    assert listed["total"] == 1
    assert listed["items"][0]["university_ids"] == [uni_two]
    assert client.get(f"{OPP}/{uuid.uuid4()}/cycles", headers=admin_headers).status_code == 404

    closed = client.post(f"{CYCLES}/{cycle_id}/close", headers=admin_headers)
    assert closed.status_code == 200
    assert closed.json()["status"] == "closed"

    db_session.expire_all()
    actions = list(
        db_session.scalars(
            select(AdminAuditLog.action)
            .where(AdminAuditLog.entity_id == uuid.UUID(cycle_id))
            .order_by(AdminAuditLog.created_at.asc())
        ).all()
    )
    assert actions == ["create", "update", "close"]
    update_audit = db_session.scalar(
        select(AdminAuditLog).where(
            AdminAuditLog.entity_id == uuid.UUID(cycle_id),
            AdminAuditLog.action == "update",
        )
    )
    assert update_audit is not None
    assert update_audit.changes is not None
    assert update_audit.changes["university_ids"] == {
        "from": sorted([uni_one, uni_two]),
        "to": [uni_two],
    }
    assert update_audit.changes["amount_max"]["from"] == "5000.00"
    assert update_audit.changes["amount_max"]["to"] in {"6000", "6000.00"}

    assert (
        client.patch(f"{CYCLES}/{uuid.uuid4()}", json={}, headers=admin_headers).status_code == 404
    )
    assert client.post(f"{CYCLES}/{uuid.uuid4()}/close", headers=admin_headers).status_code == 404
    assert client.delete(f"{CYCLES}/{cycle_id}", headers=admin_headers).status_code == 405
