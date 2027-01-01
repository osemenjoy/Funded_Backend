import threading
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session, sessionmaker

import app.modules.verification.service as verification_service
from app import cli
from app.core.enums import VerificationStatus
from app.modules.admin.models import AdminAuditLog
from app.modules.auth.models import User
from app.modules.funding.models import FundingCycle, FundingOpportunity
from app.modules.professors.models import Professor
from app.modules.verification.models import VerificationHistory
from app.modules.verification.service import (
    InconsistencyCategory,
    find_inconsistencies,
    reconstruct_state,
    record_verification,
)

OPP = "/api/v1/admin/funding-opportunities"
CYCLES = "/api/v1/admin/funding-cycles"
PROFS = "/api/v1/admin/professors"
VERIFICATIONS = "/api/v1/admin/verifications"
QUEUE = "/api/v1/admin/verification-queue"


def _create_opportunity(
    client: TestClient,
    headers: dict[str, str],
    *,
    title: str | None = None,
    source_url: str | None = "https://example.com/opportunity",
) -> dict[str, object]:
    payload: dict[str, object] = {
        "title": title or f"Funding {uuid.uuid4().hex[:8]}",
        "funding_type": "scholarship",
    }
    if source_url is not None:
        payload["source_url"] = source_url
    response = client.post(OPP, json=payload, headers=headers)
    assert response.status_code == 201, response.text
    body: dict[str, object] = response.json()
    return body


def _create_professor(
    client: TestClient,
    headers: dict[str, str],
    *,
    full_name: str | None = None,
) -> dict[str, object]:
    response = client.post(
        PROFS,
        json={"full_name": full_name or f"Professor {uuid.uuid4().hex[:8]}"},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    body: dict[str, object] = response.json()
    return body


def _create_cycle(
    client: TestClient,
    headers: dict[str, str],
    opportunity_id: str,
    *,
    cycle_name: str = "Fall",
    source_url: str | None = "https://example.com/cycle",
) -> dict[str, object]:
    payload: dict[str, object] = {
        "cycle_name": cycle_name,
        "academic_year": "2026/2027",
    }
    if source_url is not None:
        payload["source_url"] = source_url
    response = client.post(f"{OPP}/{opportunity_id}/cycles", json=payload, headers=headers)
    assert response.status_code == 201, response.text
    body: dict[str, object] = response.json()
    return body


def _verify(
    client: TestClient,
    headers: dict[str, str],
    target_type: str,
    target_id: str,
    status: str,
    *,
    evidence_url: str | None = None,
    notes: str | None = None,
    extra: dict[str, object] | None = None,
) -> object:
    payload: dict[str, object] = {
        "target_type": target_type,
        "target_id": target_id,
        "status": status,
    }
    if evidence_url is not None:
        payload["evidence_url"] = evidence_url
    if notes is not None:
        payload["notes"] = notes
    if extra:
        payload.update(extra)
    return client.post(VERIFICATIONS, json=payload, headers=headers)


def _audit_count(db_session: Session, entity_id: str | None = None) -> int:
    query = select(func.count()).select_from(AdminAuditLog)
    if entity_id is not None:
        query = query.where(AdminAuditLog.entity_id == uuid.UUID(entity_id))
    return db_session.scalar(query) or 0


def test_verification_endpoints_require_admin(
    client: TestClient, non_admin_headers: dict[str, str]
) -> None:
    payload = {
        "target_type": "professor",
        "target_id": str(uuid.uuid4()),
        "status": "rejected",
        "notes": "bad",
    }
    assert client.post(VERIFICATIONS, json=payload).status_code == 401
    assert client.post(VERIFICATIONS, json=payload, headers=non_admin_headers).status_code == 403
    assert client.get(VERIFICATIONS).status_code == 401
    assert client.get(VERIFICATIONS, headers=non_admin_headers).status_code == 403
    assert client.get(QUEUE).status_code == 401
    assert client.get(QUEUE, headers=non_admin_headers).status_code == 403


def test_verifying_each_target_type_updates_record_history_and_audit(
    client: TestClient,
    admin_headers: dict[str, str],
    admin_user: User,
    db_session: Session,
) -> None:
    opportunity = _create_opportunity(client, admin_headers)
    opportunity_id = str(opportunity["id"])
    professor = _create_professor(client, admin_headers)
    professor_id = str(professor["id"])
    cycle = _create_cycle(client, admin_headers, opportunity_id)
    cycle_id = str(cycle["id"])

    # Confirm general verification does not touch recruitment_verified_at.
    recruitment_patch = client.patch(
        f"{PROFS}/{professor_id}",
        json={"recruitment_status": "not_recruiting"},
        headers=admin_headers,
    )
    assert recruitment_patch.status_code == 200
    recruitment_verified_at = recruitment_patch.json()["recruitment_verified_at"]

    for target_type, target_id, model, fk_column in [
        ("funding_opportunity", opportunity_id, FundingOpportunity, "funding_opportunity_id"),
        ("funding_cycle", cycle_id, FundingCycle, "funding_cycle_id"),
        ("professor", professor_id, Professor, "professor_id"),
    ]:
        before_audit = _audit_count(db_session, target_id)
        response = _verify(
            client,
            admin_headers,
            target_type,
            target_id,
            "verified",
            evidence_url="https://example.com/evidence",
        )
        assert response.status_code == 201, response.text
        body = response.json()
        assert body["verification_status"] == "verified"
        assert body["verified_at"] is not None
        history = body["history"]
        assert history["target_type"] == target_type
        assert history["target_id"] == target_id
        assert history["verification_status"] == "verified"
        assert history["verification_method"] == "manual"
        assert history["verified_by"] == str(admin_user.id)
        assert history[fk_column] == target_id
        for other_column in {
            "funding_opportunity_id",
            "funding_cycle_id",
            "professor_id",
        } - {fk_column}:
            assert history[other_column] is None

        db_session.expire_all()
        record = db_session.get(model, uuid.UUID(target_id))
        assert record is not None
        assert record.verification_status is VerificationStatus.VERIFIED
        assert record.verified_at is not None

        histories = list(
            db_session.scalars(
                select(VerificationHistory).where(
                    getattr(VerificationHistory, fk_column) == uuid.UUID(target_id)
                )
            ).all()
        )
        assert len(histories) == 1
        assert histories[0].verified_by == admin_user.id

        audits = list(
            db_session.scalars(
                select(AdminAuditLog).where(AdminAuditLog.entity_id == uuid.UUID(target_id))
            ).all()
        )
        assert len(audits) == before_audit + 1
        verify_audit = [
            row for row in audits if row.action == "verify" and row.entity_type == target_type
        ]
        assert len(verify_audit) == 1
        assert verify_audit[0].admin_user_id == admin_user.id

    professor_detail = client.get(f"{PROFS}/{professor_id}", headers=admin_headers).json()
    assert professor_detail["recruitment_verified_at"] == recruitment_verified_at


def test_verification_rule_failures(
    client: TestClient, admin_headers: dict[str, str], db_session: Session
) -> None:
    opportunity = _create_opportunity(client, admin_headers)
    opportunity_id = str(opportunity["id"])
    before_audit = _audit_count(db_session, opportunity_id)

    missing_evidence = _verify(
        client, admin_headers, "funding_opportunity", opportunity_id, "verified"
    )
    assert missing_evidence.status_code == 422
    assert missing_evidence.json()["error"]["code"] == "evidence_url_required"

    for bad_url in ["not-a-url", "ftp://example.com/evidence", "https://exa mple.com"]:
        invalid_url = _verify(
            client,
            admin_headers,
            "funding_opportunity",
            opportunity_id,
            "verified",
            evidence_url=bad_url,
        )
        assert invalid_url.status_code == 422
        assert invalid_url.json()["error"]["code"] == "invalid_evidence_url"

    rejected_no_notes = _verify(
        client, admin_headers, "funding_opportunity", opportunity_id, "rejected"
    )
    assert rejected_no_notes.status_code == 422
    assert rejected_no_notes.json()["error"]["code"] == "notes_required"

    recheck_no_notes = _verify(
        client, admin_headers, "funding_opportunity", opportunity_id, "needs_recheck"
    )
    assert recheck_no_notes.status_code == 422
    assert recheck_no_notes.json()["error"]["code"] == "notes_required"

    manual_stale = _verify(client, admin_headers, "funding_opportunity", opportunity_id, "stale")
    assert manual_stale.status_code == 422
    assert manual_stale.json()["error"]["code"] == "stale_manual_forbidden"

    method_extra = _verify(
        client,
        admin_headers,
        "funding_opportunity",
        opportunity_id,
        "rejected",
        notes="bad",
        extra={"method": "automated"},
    )
    assert method_extra.status_code == 422
    assert method_extra.json()["error"]["code"] == "validation_error"

    for target_type in ["funding_opportunity", "funding_cycle", "professor"]:
        unknown = _verify(
            client,
            admin_headers,
            target_type,
            str(uuid.uuid4()),
            "rejected",
            notes="nope",
        )
        assert unknown.status_code == 404
        assert unknown.json()["error"]["code"] == "not_found"

    assert _audit_count(db_session, opportunity_id) == before_audit
    db_session.expire_all()
    record = db_session.get(FundingOpportunity, uuid.UUID(opportunity_id))
    assert record is not None
    assert record.verification_status is VerificationStatus.UNVERIFIED
    assert record.verified_at is None


def test_verifying_requires_source_url_on_opportunity_and_cycle(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    opportunity = _create_opportunity(client, admin_headers, source_url=None)
    opportunity_id = str(opportunity["id"])
    blocked_opp = _verify(
        client,
        admin_headers,
        "funding_opportunity",
        opportunity_id,
        "verified",
        evidence_url="https://example.com/evidence",
    )
    assert blocked_opp.status_code == 409
    assert blocked_opp.json()["error"]["code"] == "verification_blocked"
    assert "source_url" in blocked_opp.json()["error"]["message"]

    # Rejecting a record without source_url is allowed.
    rejected = _verify(
        client,
        admin_headers,
        "funding_opportunity",
        opportunity_id,
        "rejected",
        notes="No source available",
    )
    assert rejected.status_code == 201

    opportunity_with_source = _create_opportunity(client, admin_headers)
    cycle = _create_cycle(
        client,
        admin_headers,
        str(opportunity_with_source["id"]),
        source_url=None,
    )
    blocked_cycle = _verify(
        client,
        admin_headers,
        "funding_cycle",
        str(cycle["id"]),
        "verified",
        evidence_url="https://example.com/evidence",
    )
    assert blocked_cycle.status_code == 409
    assert "source_url" in blocked_cycle.json()["error"]["message"]


def test_archived_record_can_still_be_verified(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    opportunity = _create_opportunity(client, admin_headers)
    opportunity_id = str(opportunity["id"])
    archived = client.post(f"{OPP}/{opportunity_id}/archive", headers=admin_headers)
    assert archived.status_code == 200
    verified = _verify(
        client,
        admin_headers,
        "funding_opportunity",
        opportunity_id,
        "verified",
        evidence_url="https://example.com/evidence",
    )
    assert verified.status_code == 201


def test_automated_service_allows_stale_without_verified_by(
    client: TestClient, admin_headers: dict[str, str], db_session: Session
) -> None:
    opportunity = _create_opportunity(client, admin_headers, source_url=None)
    opportunity_id = str(opportunity["id"])
    history = record_verification(
        db_session,
        None,
        "funding_opportunity",
        uuid.UUID(opportunity_id),
        "stale",
        "automated",
    )
    assert history.verification_method.value == "automated"
    assert history.verified_by is None
    db_session.expire_all()
    record = db_session.get(FundingOpportunity, uuid.UUID(opportunity_id))
    assert record is not None
    assert record.verification_status is VerificationStatus.STALE
    audit = db_session.scalar(
        select(AdminAuditLog).where(
            AdminAuditLog.entity_id == uuid.UUID(opportunity_id),
            AdminAuditLog.action == "verify",
        )
    )
    assert audit is not None
    assert audit.admin_user_id is None


def test_verification_is_atomic_when_audit_fails(
    client: TestClient,
    admin_headers: dict[str, str],
    admin_user: User,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    opportunity = _create_opportunity(client, admin_headers)
    opportunity_id = str(opportunity["id"])
    before_audit = _audit_count(db_session, opportunity_id)

    def fail_audit(*args: object, **kwargs: object) -> None:
        raise RuntimeError("audit failure")

    monkeypatch.setattr(verification_service, "record_audit", fail_audit)
    with pytest.raises(RuntimeError):
        record_verification(
            db_session,
            admin_user,
            "funding_opportunity",
            uuid.UUID(opportunity_id),
            "verified",
            "manual",
            "https://example.com/evidence",
            None,
        )

    db_session.expire_all()
    record = db_session.get(FundingOpportunity, uuid.UUID(opportunity_id))
    assert record is not None
    assert record.verification_status is VerificationStatus.UNVERIFIED
    assert record.verified_at is None
    histories = db_session.scalar(
        select(func.count())
        .select_from(VerificationHistory)
        .where(VerificationHistory.funding_opportunity_id == uuid.UUID(opportunity_id))
    )
    assert histories == 0
    assert _audit_count(db_session, opportunity_id) == before_audit


def test_verification_replay_and_reconstruct_state(
    client: TestClient, admin_headers: dict[str, str], db_session: Session
) -> None:
    opportunity = _create_opportunity(client, admin_headers)
    opportunity_id = str(opportunity["id"])
    steps = [
        ("verified", {"evidence_url": "https://example.com/evidence-1"}),
        ("needs_recheck", {"notes": "Details may have changed"}),
        ("verified", {"evidence_url": "https://example.com/evidence-2"}),
        ("rejected", {"notes": "No longer offered"}),
    ]
    for status, kwargs in steps:
        response = _verify(
            client, admin_headers, "funding_opportunity", opportunity_id, status, **kwargs
        )
        assert response.status_code == 201, response.text
        db_session.expire_all()
        record = db_session.get(FundingOpportunity, uuid.UUID(opportunity_id))
        assert record is not None
        expected_status, expected_verified_at = reconstruct_state(
            db_session, "funding_opportunity", uuid.UUID(opportunity_id)
        )
        assert record.verification_status == expected_status
        assert record.verified_at == expected_verified_at

    history_rows = list(
        db_session.scalars(
            select(VerificationHistory)
            .where(VerificationHistory.funding_opportunity_id == uuid.UUID(opportunity_id))
            .order_by(
                VerificationHistory.verified_at.asc(),
                VerificationHistory.created_at.asc(),
                VerificationHistory.id.asc(),
            )
        ).all()
    )
    assert len(history_rows) == 4
    assert [row.verification_status.value for row in history_rows] == [
        "verified",
        "needs_recheck",
        "verified",
        "rejected",
    ]
    db_session.expire_all()
    record = db_session.get(FundingOpportunity, uuid.UUID(opportunity_id))
    assert record is not None
    assert record.verification_status is VerificationStatus.REJECTED
    assert record.verified_at == history_rows[2].verified_at


def test_manual_unverified_requires_notes(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    opportunity = _create_opportunity(client, admin_headers)
    opportunity_id = str(opportunity["id"])

    no_notes = _verify(
        client, admin_headers, "funding_opportunity", opportunity_id, "unverified"
    )
    assert no_notes.status_code == 422
    assert no_notes.json()["error"]["code"] == "notes_required"

    with_notes = _verify(
        client,
        admin_headers,
        "funding_opportunity",
        opportunity_id,
        "unverified",
        notes="Reverted after duplicate entry",
    )
    assert with_notes.status_code == 201, with_notes.text
    assert with_notes.json()["verification_status"] == "unverified"


def test_consistency_checker_and_cli(
    client: TestClient,
    admin_headers: dict[str, str],
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert find_inconsistencies(db_session) == []

    opportunity = _create_opportunity(client, admin_headers)
    opportunity_id = str(opportunity["id"])
    unexplained = _create_opportunity(client, admin_headers)
    unexplained_id = str(unexplained["id"])
    # Change the cached status directly in the database with no history row.
    db_session.execute(
        text(
            "UPDATE funding_opportunities SET verification_status = :status WHERE id = :id"
        ),
        {"status": "rejected", "id": uuid.UUID(unexplained_id)},
    )
    db_session.commit()

    inconsistencies = find_inconsistencies(db_session)
    assert len(inconsistencies) == 1
    issue = inconsistencies[0]
    assert issue.category is InconsistencyCategory.UNEXPLAINED_STATE
    assert issue.target_type.value == "funding_opportunity"
    assert issue.target_id == uuid.UUID(unexplained_id)
    assert issue.actual_status is VerificationStatus.REJECTED
    assert issue.expected_status is VerificationStatus.UNVERIFIED
    assert issue.actual_verified_at is None
    assert issue.expected_verified_at is None

    testing_session = sessionmaker(bind=db_session.get_bind(), autoflush=False, autocommit=False)
    monkeypatch.setattr(cli, "SessionLocal", testing_session)
    assert cli.main(["check-verification"]) == 1
    output = capsys.readouterr().out
    assert unexplained_id in output
    assert "UNEXPLAINED STATE" in output
    assert "MISMATCH" not in output

    # Restore the direct edit and create a history-backed record.
    db_session.execute(
        text(
            "UPDATE funding_opportunities SET verification_status = :status WHERE id = :id"
        ),
        {"status": "unverified", "id": uuid.UUID(unexplained_id)},
    )
    db_session.commit()
    assert find_inconsistencies(db_session) == []

    response = _verify(
        client,
        admin_headers,
        "funding_opportunity",
        opportunity_id,
        "verified",
        evidence_url="https://example.com/evidence",
    )
    assert response.status_code == 201
    assert find_inconsistencies(db_session) == []

    db_session.expire_all()
    row = db_session.get(FundingOpportunity, uuid.UUID(opportunity_id))
    assert row is not None
    row.verification_status = VerificationStatus.REJECTED
    db_session.commit()

    inconsistencies = find_inconsistencies(db_session)
    assert len(inconsistencies) == 1
    issue = inconsistencies[0]
    assert issue.category is InconsistencyCategory.MISMATCH
    assert issue.target_type.value == "funding_opportunity"
    assert issue.target_id == uuid.UUID(opportunity_id)
    assert issue.actual_status is VerificationStatus.REJECTED
    assert issue.expected_status is VerificationStatus.VERIFIED

    assert cli.main(["check-verification"]) == 1
    output = capsys.readouterr().out
    assert opportunity_id in output
    assert "MISMATCH" in output
    assert "UNEXPLAINED STATE" not in output

    db_session.expire_all()
    row = db_session.get(FundingOpportunity, uuid.UUID(opportunity_id))
    assert row is not None
    row.verification_status = VerificationStatus.VERIFIED
    db_session.commit()
    assert cli.main(["check-verification"]) == 0
    assert "No verification inconsistencies found" in capsys.readouterr().out


def test_concurrent_verifications_serialize_on_row_lock(
    client: TestClient,
    admin_headers: dict[str, str],
    admin_user: User,
    db_session: Session,
) -> None:
    opportunity = _create_opportunity(client, admin_headers)
    opportunity_id = uuid.UUID(str(opportunity["id"]))
    testing_session = sessionmaker(bind=db_session.get_bind(), autoflush=False, autocommit=False)
    barrier = threading.Barrier(2)
    errors: list[BaseException] = []

    def worker(status: str, evidence_url: str | None, notes: str | None) -> None:
        try:
            with testing_session() as thread_db:
                admin = thread_db.get(User, admin_user.id)
                barrier.wait()
                record_verification(
                    thread_db,
                    admin,
                    "funding_opportunity",
                    opportunity_id,
                    status,
                    "manual",
                    evidence_url,
                    notes,
                )
        except BaseException as exc:  # pragma: no cover - surfaced by assertion
            errors.append(exc)

    threads = [
        threading.Thread(
            target=worker,
            args=("verified", "https://example.com/evidence", None),
        ),
        threading.Thread(
            target=worker,
            args=("rejected", None, "Concurrent rejection"),
        ),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert errors == []
    db_session.expire_all()
    record = db_session.get(FundingOpportunity, opportunity_id)
    assert record is not None
    expected_status, expected_verified_at = reconstruct_state(
        db_session, "funding_opportunity", opportunity_id
    )
    assert record.verification_status == expected_status
    assert record.verified_at == expected_verified_at
    histories = db_session.scalar(
        select(func.count())
        .select_from(VerificationHistory)
        .where(VerificationHistory.funding_opportunity_id == opportunity_id)
    )
    assert histories == 2


def test_publish_gate_requires_verified_status(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    opportunity = _create_opportunity(client, admin_headers)
    opportunity_id = str(opportunity["id"])

    unverified = client.post(f"{OPP}/{opportunity_id}/publish", headers=admin_headers)
    assert unverified.status_code == 409
    assert "verification_status" in unverified.json()["error"]["message"]

    rejected = _verify(
        client, admin_headers, "funding_opportunity", opportunity_id, "rejected", notes="bad"
    )
    assert rejected.status_code == 201
    after_rejected = client.post(f"{OPP}/{opportunity_id}/publish", headers=admin_headers)
    assert after_rejected.status_code == 409
    assert "verification_status" in after_rejected.json()["error"]["message"]

    recheck = _verify(
        client,
        admin_headers,
        "funding_opportunity",
        opportunity_id,
        "needs_recheck",
        notes="recheck",
    )
    assert recheck.status_code == 201
    after_recheck = client.post(f"{OPP}/{opportunity_id}/publish", headers=admin_headers)
    assert after_recheck.status_code == 409

    verified = _verify(
        client,
        admin_headers,
        "funding_opportunity",
        opportunity_id,
        "verified",
        evidence_url="https://example.com/evidence",
    )
    assert verified.status_code == 201
    published = client.post(f"{OPP}/{opportunity_id}/publish", headers=admin_headers)
    assert published.status_code == 200
    assert published.json()["status"] == "published"


def test_verification_queue_ordering_filters_and_exclusion(
    client: TestClient, admin_headers: dict[str, str], db_session: Session
) -> None:
    now = datetime.now(UTC)
    opp_oldest = _create_opportunity(client, admin_headers, title="Oldest Unverified")
    opp_oldest_id = uuid.UUID(str(opp_oldest["id"]))
    opp_recheck = _create_opportunity(client, admin_headers, title="Recheck Opportunity")
    opp_recheck_id = uuid.UUID(str(opp_recheck["id"]))
    professor = _create_professor(client, admin_headers, full_name="Stale Professor")
    professor_id = uuid.UUID(str(professor["id"]))
    cycle = _create_cycle(client, admin_headers, str(opp_oldest_id), cycle_name="Recheck Cycle")
    cycle_id = uuid.UUID(str(cycle["id"]))
    verified = _create_opportunity(client, admin_headers, title="Verified Opportunity")
    verified_id = str(verified["id"])

    recheck_opp = _verify(
        client,
        admin_headers,
        "funding_opportunity",
        str(opp_recheck_id),
        "needs_recheck",
        notes="needs review",
    )
    assert recheck_opp.status_code == 201
    recheck_cycle = _verify(
        client,
        admin_headers,
        "funding_cycle",
        str(cycle_id),
        "needs_recheck",
        notes="cycle needs review",
    )
    assert recheck_cycle.status_code == 201
    record_verification(db_session, None, "professor", professor_id, "stale", "automated")
    verified_response = _verify(
        client,
        admin_headers,
        "funding_opportunity",
        verified_id,
        "verified",
        evidence_url="https://example.com/evidence",
    )
    assert verified_response.status_code == 201

    db_session.expire_all()
    for model, target_id, created_at in [
        (FundingOpportunity, opp_oldest_id, now - timedelta(days=10)),
        (FundingOpportunity, opp_recheck_id, now - timedelta(days=8)),
        (Professor, professor_id, now - timedelta(days=6)),
        (FundingCycle, cycle_id, now - timedelta(days=4)),
    ]:
        row = db_session.get(model, target_id)
        assert row is not None
        row.created_at = created_at
    db_session.commit()

    queue_response = client.get(QUEUE, headers=admin_headers)
    assert queue_response.status_code == 200
    queue = queue_response.json()
    assert queue["total"] == 4
    assert [item["id"] for item in queue["items"]] == [
        str(opp_oldest_id),
        str(opp_recheck_id),
        str(professor_id),
        str(cycle_id),
    ]
    assert [item["verification_status"] for item in queue["items"]] == [
        "unverified",
        "needs_recheck",
        "stale",
        "needs_recheck",
    ]
    assert queue["items"][0]["display_name"] == "Oldest Unverified"
    assert queue["items"][1]["display_name"] == "Recheck Opportunity"
    assert queue["items"][2]["display_name"] == "Stale Professor"
    assert queue["items"][3]["display_name"] == "Recheck Cycle"
    assert all(item["age_days"] >= 0 for item in queue["items"])
    assert queue["items"][0]["age_days"] >= 9
    assert str(verified_id) not in {item["id"] for item in queue["items"]}

    professor_queue = client.get(
        QUEUE, params={"target_type": "professor"}, headers=admin_headers
    ).json()
    assert [item["id"] for item in professor_queue["items"]] == [str(professor_id)]

    recheck_queue = client.get(
        QUEUE, params={"status": "needs_recheck"}, headers=admin_headers
    ).json()
    assert [item["id"] for item in recheck_queue["items"]] == [
        str(opp_recheck_id),
        str(cycle_id),
    ]

    combined = client.get(
        QUEUE,
        params={"target_type": "funding_opportunity", "status": "unverified"},
        headers=admin_headers,
    ).json()
    assert [item["id"] for item in combined["items"]] == [str(opp_oldest_id)]

    verified_filter = client.get(QUEUE, params={"status": "verified"}, headers=admin_headers).json()
    assert verified_filter["total"] == 0
    assert verified_filter["items"] == []

    paged = client.get(QUEUE, params={"limit": 2, "offset": 1}, headers=admin_headers).json()
    assert [item["id"] for item in paged["items"]] == [
        str(opp_recheck_id),
        str(professor_id),
    ]
    assert client.get(QUEUE, params={"limit": 101}, headers=admin_headers).status_code == 422


def test_verifications_list_filters_ordering_and_pagination(
    client: TestClient, admin_headers: dict[str, str], admin_user: User
) -> None:
    opportunity = _create_opportunity(client, admin_headers)
    opportunity_id = str(opportunity["id"])
    professor = _create_professor(client, admin_headers)
    professor_id = str(professor["id"])

    first = _verify(
        client,
        admin_headers,
        "funding_opportunity",
        opportunity_id,
        "rejected",
        notes="first",
    )
    assert first.status_code == 201
    second = _verify(
        client,
        admin_headers,
        "professor",
        professor_id,
        "verified",
        evidence_url="https://example.com/evidence",
    )
    assert second.status_code == 201
    third = _verify(
        client,
        admin_headers,
        "funding_opportunity",
        opportunity_id,
        "needs_recheck",
        notes="third",
    )
    assert third.status_code == 201

    all_history = client.get(VERIFICATIONS, headers=admin_headers).json()
    assert all_history["total"] == 3
    assert [item["id"] for item in all_history["items"]] == [
        third.json()["history"]["id"],
        second.json()["history"]["id"],
        first.json()["history"]["id"],
    ]

    by_target_type = client.get(
        VERIFICATIONS, params={"target_type": "professor"}, headers=admin_headers
    ).json()
    assert [item["id"] for item in by_target_type["items"]] == [second.json()["history"]["id"]]

    by_target_id = client.get(
        VERIFICATIONS, params={"target_id": opportunity_id}, headers=admin_headers
    ).json()
    assert by_target_id["total"] == 2

    by_status = client.get(
        VERIFICATIONS, params={"status": "rejected"}, headers=admin_headers
    ).json()
    assert [item["id"] for item in by_status["items"]] == [first.json()["history"]["id"]]

    by_user = client.get(
        VERIFICATIONS, params={"verified_by": str(admin_user.id)}, headers=admin_headers
    ).json()
    assert by_user["total"] == 3

    paged = client.get(
        VERIFICATIONS, params={"limit": 1, "offset": 1}, headers=admin_headers
    ).json()
    assert paged["total"] == 3
    assert [item["id"] for item in paged["items"]] == [second.json()["history"]["id"]]
    assert (
        client.get(VERIFICATIONS, params={"limit": 101}, headers=admin_headers).status_code == 422
    )
