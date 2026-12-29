import uuid

from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.modules.admin.models import AdminAuditLog

BASE = "/api/v1/admin/universities"


def _payload(**overrides: object) -> dict[str, object]:
    suffix = uuid.uuid4().hex[:8]
    data: dict[str, object] = {
        "name": f"University of {suffix}",
        "country": "Canada",
        "province": "ON",
    }
    data.update(overrides)
    return data


def _create(
    client: TestClient, admin_headers: dict[str, str], **overrides: object
) -> dict[str, object]:
    response = client.post(BASE, json=_payload(**overrides), headers=admin_headers)
    assert response.status_code == 201, response.text
    body: dict[str, object] = response.json()
    return body


def _audit_count(db_session: Session, entity_id: str | None = None) -> int:
    query = select(func.count()).select_from(AdminAuditLog)
    if entity_id is not None:
        query = query.where(AdminAuditLog.entity_id == uuid.UUID(entity_id))
    return db_session.scalar(query) or 0


def test_university_endpoints_require_admin(
    client: TestClient, non_admin_headers: dict[str, str]
) -> None:
    assert client.get(BASE).status_code == 401
    assert client.get(BASE, headers=non_admin_headers).status_code == 403
    assert client.post(BASE, json=_payload()).status_code == 401
    assert client.post(BASE, json=_payload(), headers=non_admin_headers).status_code == 403


def test_university_crud_and_audit(
    client: TestClient, admin_headers: dict[str, str], db_session: Session
) -> None:
    before = _audit_count(db_session)
    created = _create(client, admin_headers, name="  University of Toronto  ", province="on")
    university_id = created["id"]
    assert isinstance(university_id, str)
    assert created["name"] == "University of Toronto"
    assert created["province"] == "ON"
    assert created["slug"] == "university-of-toronto"
    assert created["is_active"] is True
    assert _audit_count(db_session) == before + 1

    fetched = client.get(f"{BASE}/{university_id}", headers=admin_headers)
    assert fetched.status_code == 200
    assert fetched.json()["id"] == university_id

    patched = client.patch(
        f"{BASE}/{university_id}",
        json={"city": "Toronto", "description": "Public research university"},
        headers=admin_headers,
    )
    assert patched.status_code == 200
    assert patched.json()["city"] == "Toronto"

    db_session.expire_all()
    audits = list(
        db_session.scalars(
            select(AdminAuditLog)
            .where(AdminAuditLog.entity_id == uuid.UUID(university_id))
            .order_by(AdminAuditLog.created_at.asc())
        ).all()
    )
    assert [row.action for row in audits] == ["create", "update"]
    assert audits[1].changes == {
        "city": {"from": None, "to": "Toronto"},
        "description": {"from": None, "to": "Public research university"},
    }


def test_university_slug_collision_appends_suffix(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    first = _create(client, admin_headers, name="Collision University")
    second = _create(client, admin_headers, name="Collision University")
    third = _create(client, admin_headers, name="Collision University")

    assert first["slug"] == "collision-university"
    assert second["slug"] == "collision-university-2"
    assert third["slug"] == "collision-university-3"


def test_university_explicit_duplicate_slug_conflict(
    client: TestClient, admin_headers: dict[str, str], db_session: Session
) -> None:
    _create(client, admin_headers, country="Canada", slug="same-slug")
    before = _audit_count(db_session)

    response = client.post(
        BASE,
        json=_payload(country="Canada", slug="same-slug"),
        headers=admin_headers,
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "conflict"
    assert _audit_count(db_session) == before


def test_university_province_validation(
    client: TestClient, admin_headers: dict[str, str], db_session: Session
) -> None:
    before = _audit_count(db_session)
    missing = client.post(
        BASE,
        json={"name": "No Province", "country": "Canada"},
        headers=admin_headers,
    )
    assert missing.status_code == 422
    assert missing.json()["error"]["code"] == "invalid_province"

    invalid = client.post(
        BASE,
        json={"name": "Bad Province", "country": "Canada", "province": "XX"},
        headers=admin_headers,
    )
    assert invalid.status_code == 422
    assert _audit_count(db_session) == before

    other_country = client.post(
        BASE,
        json={"name": "Foreign University", "country": "Germany", "province": "Bavaria"},
        headers=admin_headers,
    )
    assert other_country.status_code == 201
    assert other_country.json()["province"] == "Bavaria"


def test_university_list_filters_sorting_and_pagination(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    created = [
        _create(
            client,
            admin_headers,
            name=f"{name} University",
            province=province,
            country="Canada",
        )
        for name, province in [
            ("Zulu", "BC"),
            ("Alpha", "ON"),
            ("Beta", "ON"),
            ("Gamma", "BC"),
        ]
    ]
    assert all(item["id"] for item in created)

    all_items = client.get(BASE, headers=admin_headers).json()
    assert all_items["total"] == 4
    assert all_items["limit"] == 25
    assert all_items["offset"] == 0
    assert [item["name"] for item in all_items["items"]] == [
        "Alpha University",
        "Beta University",
        "Gamma University",
        "Zulu University",
    ]

    filtered = client.get(
        BASE,
        params={"q": "beta", "province": "on", "is_active": "true"},
        headers=admin_headers,
    ).json()
    assert filtered["total"] == 1
    assert filtered["items"][0]["name"] == "Beta University"

    page = client.get(BASE, params={"limit": 2, "offset": 1}, headers=admin_headers).json()
    assert page["total"] == 4
    assert page["limit"] == 2
    assert page["offset"] == 1
    assert [item["name"] for item in page["items"]] == ["Beta University", "Gamma University"]

    too_large = client.get(BASE, params={"limit": 101}, headers=admin_headers)
    assert too_large.status_code == 422


def test_university_deactivate_keeps_references_and_activate(
    client: TestClient, admin_headers: dict[str, str], db_session: Session
) -> None:
    university = _create(client, admin_headers, name="Referenced University")
    university_id = str(university["id"])

    professor_response = client.post(
        "/api/v1/admin/professors",
        json={"full_name": "Ada Lovelace"},
        headers=admin_headers,
    )
    assert professor_response.status_code == 201
    professor_id = professor_response.json()["id"]
    affiliation_response = client.post(
        f"/api/v1/admin/professors/{professor_id}/affiliations",
        json={"university_id": university_id, "is_primary": True},
        headers=admin_headers,
    )
    assert affiliation_response.status_code == 201

    deactivated = client.post(f"{BASE}/{university_id}/deactivate", headers=admin_headers)
    assert deactivated.status_code == 200
    assert deactivated.json()["is_active"] is False

    professor_detail = client.get(
        f"/api/v1/admin/professors/{professor_id}", headers=admin_headers
    ).json()
    assert len(professor_detail["affiliations"]) == 1
    assert professor_detail["affiliations"][0]["university_id"] == university_id

    activated = client.post(f"{BASE}/{university_id}/activate", headers=admin_headers)
    assert activated.status_code == 200
    assert activated.json()["is_active"] is True

    db_session.expire_all()
    actions = list(
        db_session.scalars(
            select(AdminAuditLog.action)
            .where(
                AdminAuditLog.entity_id == uuid.UUID(university_id),
                AdminAuditLog.action.in_(["deactivate", "activate"]),
            )
            .order_by(AdminAuditLog.created_at.asc())
        ).all()
    )
    assert actions == ["deactivate", "activate"]


def test_university_unknown_id_returns_404(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    unknown = uuid.uuid4()
    for method, url, kwargs in [
        ("get", f"{BASE}/{unknown}", {}),
        ("patch", f"{BASE}/{unknown}", {"json": {"city": "X"}}),
        ("post", f"{BASE}/{unknown}/deactivate", {}),
        ("post", f"{BASE}/{unknown}/activate", {}),
    ]:
        response = client.request(method, url, headers=admin_headers, **kwargs)
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "not_found"


def test_university_rejects_verification_fields_and_writes_no_audit(
    client: TestClient, admin_headers: dict[str, str], db_session: Session
) -> None:
    before = _audit_count(db_session)
    response = client.post(
        BASE,
        json=_payload(verification_status="verified", verified_at="2026-01-01T00:00:00Z"),
        headers=admin_headers,
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"
    assert _audit_count(db_session) == before

    university = _create(client, admin_headers)
    university_id = str(university["id"])
    before = _audit_count(db_session)
    patch = client.patch(
        f"{BASE}/{university_id}",
        json={"verification_status": "verified"},
        headers=admin_headers,
    )
    assert patch.status_code == 422
    assert _audit_count(db_session) == before


def test_university_delete_is_not_allowed(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    university = _create(client, admin_headers)
    response = client.delete(f"{BASE}/{university['id']}", headers=admin_headers)
    assert response.status_code == 405
