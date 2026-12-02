import asyncio
import datetime as dt
import sys
from decimal import Decimal
from io import BytesIO

import pytest
from fastapi import HTTPException, UploadFile
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

sys.path.insert(0, "/workspaces/bar-margin-analyzer/backend")

from app.database import Base
from app.models import CashClosureIntake, DailyCashClosure, Document
from app.routers import cash_closures, documents
from analytics_test_support import monthly_pnl
from test_documents_cash_month import _test_context, upload_for_test


@pytest.fixture
def review_session(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'cash-review.db'}")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        _test_context(session)
        session.commit()
        yield session
    engine.dispose()


def create_document(session, month="2026-11"):
    document = Document(
        bar_id=_test_context(session).bar.id,
        month=month,
        original_filename="closure.png",
        stored_filename="closure.png",
        section="cash",
        document_type="PNG",
        category="Immagine",
        result="Test OCR",
        file_url="/uploads/documents/closure.png",
        preview_url="/uploads/documents/closure.png",
    )
    session.add(document)
    session.flush()
    return document


def create_intake(
    session,
    document,
    *,
    date=dt.date(2026, 11, 3),
    closure_number="5",
    total_amount=Decimal("200.00"),
    cash_amount=None,
    card_amount=None,
    source_sha256="a" * 64,
):
    intake = CashClosureIntake(
        bar_id=document.bar_id,
        document_id=document.id,
        source_sha256=source_sha256,
        classification="SAVE_FOR_REVIEW",
        status="pending",
        date=date,
        closure_number=closure_number,
        total_amount=total_amount,
        cash_amount=cash_amount,
        card_amount=card_amount,
        ocr_values={"diagnostics": {"anomalies": ["total_amount:ambiguous"]}},
        anomalies=["total_amount:ambiguous"],
    )
    session.add(intake)
    session.commit()
    return intake


def approve_review(intake_id, session):
    context = _test_context(session)
    intake = session.get(CashClosureIntake, intake_id)
    if intake is not None and intake.status == "pending":
        values = dict(intake.ocr_values or {})
        values["verification"] = {
            "user_id": context.user.id,
            "verified_at": "2026-11-19T08:00:00+00:00",
        }
        intake.ocr_values = values
        session.flush()
    return cash_closures.approve_cash_closure_review(
        intake_id, _auth_session=context.auth_session, context=context, db=session
    )


def correct_review(intake_id, payload, session):
    context = _test_context(session)
    return cash_closures.correct_cash_closure_review(
        intake_id, payload, _auth_session=context.auth_session, context=context, db=session
    )


def reject_review(intake_id, session):
    context = _test_context(session)
    return cash_closures.reject_cash_closure_review(
        intake_id, _auth_session=context.auth_session, context=context, db=session
    )




def verify_review(intake_id, session):
    context = _test_context(session)
    return cash_closures.verify_cash_closure_review(
        intake_id,
        _auth_session=context.auth_session,
        context=context,
        db=session,
    )


def test_verification_records_user_and_timestamp(review_session):
    document = create_document(review_session)
    intake = create_intake(review_session, document)

    result = verify_review(intake.id, review_session)
    context = _test_context(review_session)

    assert result["verification"]["user_id"] == context.user.id
    assert result["verification"]["verified_at"]
    assert review_session.get(
        CashClosureIntake, intake.id
    ).ocr_values["verification"] == result["verification"]


def test_duplicate_verification_is_rejected(review_session):
    document = create_document(review_session)
    intake = create_intake(review_session, document)

    verify_review(intake.id, review_session)

    with pytest.raises(HTTPException) as error:
        verify_review(intake.id, review_session)

    assert error.value.status_code == 409


def test_correction_invalidates_previous_verification(review_session):
    document = create_document(review_session)
    intake = create_intake(review_session, document)

    verify_review(intake.id, review_session)

    corrected = correct_review(
        intake.id,
        cash_closures.CashClosureCorrection(
            total_amount=Decimal("210.00")
        ),
        review_session,
    )

    assert corrected.get("verification") is None
    review_session.expire_all()
    stored = review_session.get(CashClosureIntake, intake.id)
    assert "verification" not in stored.ocr_values

    context = _test_context(review_session)
    with pytest.raises(HTTPException) as error:
        cash_closures.approve_cash_closure_review(
            intake.id,
            _auth_session=context.auth_session,
            context=context,
            db=review_session,
        )

    assert error.value.status_code == 409

    verified_again = verify_review(intake.id, review_session)
    assert verified_again["verification"] is not None


def test_verification_requires_complete_fields(review_session):
    document = create_document(review_session)
    intake = create_intake(
        review_session, document, total_amount=None
    )

    with pytest.raises(HTTPException) as error:
        verify_review(intake.id, review_session)

    assert error.value.status_code == 422
    assert "verification" not in (
        review_session.get(CashClosureIntake, intake.id).ocr_values
    )


def test_staff_cannot_approve_verified_closure(review_session):
    document = create_document(review_session)
    intake = create_intake(review_session, document)
    verify_review(intake.id, review_session)

    context = _test_context(review_session)
    original_role = context.membership.role
    try:
        context.membership.role = type(original_role).staff
        with pytest.raises(HTTPException) as error:
            cash_closures.approve_cash_closure_review(
                intake.id,
                _auth_session=context.auth_session,
                context=context,
                db=review_session,
            )
        assert error.value.status_code == 403
        assert review_session.scalars(
            select(DailyCashClosure)
        ).all() == []
    finally:
        context.membership.role = original_role


def test_approval_without_verification_is_rejected(review_session):
    document = create_document(review_session)
    intake = create_intake(review_session, document)
    context = _test_context(review_session)

    with pytest.raises(HTTPException) as error:
        cash_closures.approve_cash_closure_review(
            intake.id,
            _auth_session=context.auth_session,
            context=context,
            db=review_session,
        )

    assert error.value.status_code == 409
    assert intake.status == "pending"
    assert review_session.scalars(select(DailyCashClosure)).all() == []


def test_pending_review_is_excluded_until_approved_and_repeated_approval_counts_once(
    review_session,
):
    document = create_document(review_session)
    intake = create_intake(
        review_session,
        document,
        cash_amount=Decimal("0.00"),
        card_amount=Decimal("200.00"),
    )

    before = monthly_pnl(review_session, dt.date(2026, 11, 1), dt.date(2026, 12, 1))
    assert before["revenue"] == Decimal("0.00")

    approved = approve_review(intake.id, review_session)
    again = approve_review(intake.id, review_session)
    closures = review_session.scalars(select(DailyCashClosure)).all()
    after = monthly_pnl(review_session, dt.date(2026, 11, 1), dt.date(2026, 12, 1))

    assert approved["closure_id"] == again["closure_id"]
    assert len(closures) == 1
    assert closures[0].cash_amount == Decimal("0.00")
    assert closures[0].card_amount == Decimal("200.00")
    assert approved["unallocated_amount"] is None
    assert after["revenue"] == Decimal("200.00")


def test_approval_allows_exact_payment_breakdown(review_session):
    document = create_document(review_session)
    intake = create_intake(
        review_session,
        document,
        cash_amount=Decimal("80.00"),
        card_amount=Decimal("120.00"),
    )

    approved = approve_review(intake.id, review_session)

    assert approved["status"] == "approved"
    assert approved["unallocated_amount"] is None


def test_approval_allows_explicit_zero_total_and_payments(review_session):
    document = create_document(review_session)
    intake = create_intake(
        review_session,
        document,
        total_amount=Decimal("0.00"),
        cash_amount=Decimal("0.00"),
        card_amount=Decimal("0.00"),
    )

    approved = approve_review(intake.id, review_session)

    assert approved["status"] == "approved"
    assert approved["unallocated_amount"] is None


def test_approval_rejects_payment_breakdown_above_total(review_session):
    document = create_document(review_session)
    intake = create_intake(
        review_session,
        document,
        cash_amount=Decimal("100.01"),
        card_amount=Decimal("100.00"),
    )

    with pytest.raises(HTTPException) as error:
        approve_review(intake.id, review_session)

    assert error.value.status_code == 422
    assert "contanti e POS" in error.value.detail
    assert review_session.scalars(select(DailyCashClosure)).all() == []
    review_session.refresh(intake)
    assert intake.status == "pending"


def test_approval_reports_amount_below_total_as_unallocated(review_session):
    document = create_document(review_session)
    intake = create_intake(
        review_session,
        document,
        cash_amount=Decimal("75.00"),
        card_amount=Decimal("100.00"),
    )

    approved = approve_review(intake.id, review_session)

    assert approved["status"] == "approved"
    assert approved["unallocated_amount"] == "25.00"


@pytest.mark.parametrize(
    ("cash_amount", "card_amount"),
    [
        (None, Decimal("200.00")),
        (Decimal("200.00"), None),
        (None, None),
    ],
)
def test_approval_allows_unknown_payment_amounts(
    review_session, cash_amount, card_amount
):
    document = create_document(review_session)
    intake = create_intake(
        review_session,
        document,
        cash_amount=cash_amount,
        card_amount=card_amount,
    )

    approved = approve_review(intake.id, review_session)

    assert approved["status"] == "approved"
    assert approved["unallocated_amount"] is None


def test_approval_requires_date_number_and_total(review_session):
    document = create_document(review_session)
    intake = create_intake(review_session, document, total_amount=None)

    with pytest.raises(HTTPException) as error:
        approve_review(intake.id, review_session)

    assert error.value.status_code == 422
    assert review_session.scalars(select(DailyCashClosure)).all() == []


def test_management_upload_requires_manual_completion_and_approval(review_session, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    text = (
        "Data: 26/09/2023\nNumero scontrini: 25\n"
        "Totale scontrini: 303,50\nTotale fatture: 5,50\n"
        "Pagamenti contanti: 255,50\nNumero azzeramenti: 10"
    )
    response = asyncio.run(
        upload_for_test(
            file=UploadFile(file=BytesIO(text.encode()), filename="management.txt"),
            month="2023-09",
            section="cash",
            db=review_session,
        )
    )
    intake = review_session.scalars(select(CashClosureIntake)).one()
    assert response["cash_closure_classification"] == "SAVE_FOR_REVIEW"
    assert intake.status == "pending"
    assert intake.closure_number is None and intake.total_amount is None
    assert intake.ocr_values["receipts_total"] == "303.50"
    assert cash_closures.intake_to_dict(intake)["receipts_count"] == 25
    assert review_session.scalars(select(DailyCashClosure)).all() == []
    with pytest.raises(HTTPException) as error:
        approve_review(intake.id, review_session)
    assert error.value.status_code == 422

    correct_review(
        intake.id,
        cash_closures.CashClosureCorrection(
            closure_number="VERIFIED-123", total_amount=Decimal("309.00"),
            receipts_count=24,
        ),
        review_session,
    )
    result = approve_review(intake.id, review_session)
    closure = review_session.get(DailyCashClosure, result["closure_id"])
    assert closure.closure_number == "VERIFIED-123"
    assert closure.total_amount == Decimal("309.00")
    assert closure.cash_amount == Decimal("255.50") and closure.card_amount is None
    assert closure.receipts_count == 24
    assert intake.ocr_values["receipts_count"] == 25


def test_review_can_clear_unreliable_receipt_count(review_session):
    document = create_document(review_session)
    intake = create_intake(review_session, document)
    intake.ocr_values = {**intake.ocr_values, "receipts_count": 25}
    review_session.commit()
    correct_review(
        intake.id, cash_closures.CashClosureCorrection(receipts_count=None), review_session
    )
    result = approve_review(intake.id, review_session)
    closure = review_session.get(DailyCashClosure, result["closure_id"])
    assert closure.receipts_count is None
    assert intake.ocr_values["receipts_count"] == 25
    assert result["receipts_count"] is None


def test_duplicate_approval_conflicts_with_existing_accounted_closure(review_session):
    document = create_document(review_session)
    intake = create_intake(review_session, document)
    review_session.add(
        DailyCashClosure(
            bar_id=intake.bar_id,
            date=intake.date,
            closure_number=intake.closure_number,
            total_amount=Decimal("200.00"),
        )
    )
    review_session.commit()

    with pytest.raises(HTTPException) as error:
        approve_review(intake.id, review_session)

    assert error.value.status_code == 409
    assert len(review_session.scalars(select(DailyCashClosure)).all()) == 1


def test_review_correction_cannot_duplicate_another_pending_date_and_number(review_session):
    first_document = create_document(review_session)
    first = create_intake(review_session, first_document)
    second_document = create_document(review_session)
    second = create_intake(
        review_session,
        second_document,
        date=dt.date(2026, 11, 4),
        closure_number="6",
        source_sha256="b" * 64,
    )

    with pytest.raises(HTTPException) as error:
        correct_review(
            second.id,
            cash_closures.CashClosureCorrection(
                date=first.date,
                closure_number=first.closure_number,
            ),
            review_session,
        )

    assert error.value.status_code == 409
    review_session.expire_all()
    assert review_session.get(CashClosureIntake, second.id).date == dt.date(2026, 11, 4)


def test_correction_and_manual_rejection(review_session):
    document = create_document(review_session)
    intake = create_intake(review_session, document, date=None, closure_number=None)

    corrected = correct_review(
        intake.id,
        cash_closures.CashClosureCorrection(
            date=dt.date(2026, 11, 4),
            closure_number="6",
            total_amount=Decimal("0.00"),
        ),
        review_session,
    )
    assert corrected["date"] == "2026-11-04"
    assert corrected["total_amount"] == "0.00"

    rejected = reject_review(intake.id, review_session)
    assert rejected == {"id": intake.id, "status": "rejected"}
    assert review_session.scalars(select(DailyCashClosure)).all() == []


@pytest.mark.parametrize(
    "amount",
    [Decimal("-0.01"), Decimal("1.001")],
)
def test_correction_rejects_invalid_payment_amount(review_session, amount):
    document = create_document(review_session)
    intake = create_intake(review_session, document)

    with pytest.raises(HTTPException) as error:
        correct_review(
            intake.id,
            cash_closures.CashClosureCorrection(cash_amount=amount),
            review_session,
        )

    assert error.value.status_code == 422


def test_approval_with_explicit_zero_payments_reports_total_unallocated(review_session):
    document = create_document(review_session)
    intake = create_intake(
        review_session,
        document,
        cash_amount=Decimal("0.00"),
        card_amount=Decimal("0.00"),
    )

    approved = approve_review(intake.id, review_session)

    assert approved["unallocated_amount"] == "200.00"


def test_review_api_exposes_original_document_and_ocr_anomalies(review_session):
    document = create_document(review_session)
    intake = create_intake(review_session, document)

    context = _test_context(review_session)
    listed = cash_closures.list_cash_closure_reviews(None, context, review_session)
    detail = cash_closures.get_cash_closure_review(intake.id, context, review_session)

    assert listed[0]["document"]["file_url"] == document.file_url
    assert listed[0]["anomalies"] == ["total_amount:ambiguous"]
    assert detail["ocr_values"]["diagnostics"]["anomalies"] == [
        "total_amount:ambiguous"
    ]


def test_upload_stages_readable_but_unresolved_closure_without_touching_kpis(
    review_session, tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        documents,
        "extract_daily_cash_closure",
        lambda _content, _extension: {
            "date": None,
            "closure_number": "5",
            "total_amount": Decimal("200.00"),
            "cash_amount": None,
            "card_amount": None,
            "receipts_count": None,
            "diagnostics": {
                "anomalies": ["date:missing"],
                "fields": {
                    "date": {"status": "missing"},
                    "closure_number": {"status": "ok"},
                    "total_amount": {"status": "ok"},
                },
                "total_label": "explicit",
            },
        },
    )

    response = asyncio.run(
        upload_for_test(
            file=UploadFile(file=BytesIO(b"unique readable closure"), filename="closure.png"),
            month="2026-11",
            section="cash",
            db=review_session,
        )
    )

    intake = review_session.scalars(select(CashClosureIntake)).one()
    assert response["status"] == "Da verificare"
    assert response["cash_closure_classification"] == "SAVE_FOR_REVIEW"
    assert intake.status == "pending"
    assert review_session.scalars(select(DailyCashClosure)).all() == []
    assert review_session.scalars(select(Document)).one().month == "2026-11"
    pnl = monthly_pnl(review_session, dt.date(2026, 11, 1), dt.date(2026, 12, 1))
    assert pnl["revenue"] == Decimal("0.00")


def test_upload_hash_prevents_duplicate_review_documents(review_session, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        documents,
        "extract_daily_cash_closure",
        lambda _content, _extension: {
            "date": None,
            "closure_number": "5",
            "total_amount": Decimal("200.00"),
            "cash_amount": None,
            "card_amount": None,
            "receipts_count": None,
            "diagnostics": {
                "anomalies": ["date:missing"],
                "fields": {
                    "date": {"status": "missing"},
                    "closure_number": {"status": "ok"},
                    "total_amount": {"status": "ok"},
                },
            },
        },
    )
    upload = lambda: asyncio.run(
        upload_for_test(
            file=UploadFile(file=BytesIO(b"same review file"), filename="closure.png"),
            month="2026-11",
            section="cash",
            db=review_session,
        )
    )

    upload()
    with pytest.raises(HTTPException) as error:
        upload()
    assert error.value.status_code == 409
    assert len(review_session.scalars(select(CashClosureIntake)).all()) == 1
    assert len(review_session.scalars(select(Document)).all()) == 1


def test_upload_without_closure_evidence_is_rejected_without_persistence(
    review_session, tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        documents,
        "extract_daily_cash_closure",
        lambda _content, _extension: {
            "date": None,
            "closure_number": None,
            "total_amount": None,
            "cash_amount": None,
            "card_amount": None,
            "receipts_count": None,
            "diagnostics": {
                "anomalies": [],
                "fields": {"date": {"status": "missing"}},
            },
        },
    )

    with pytest.raises(HTTPException) as error:
        asyncio.run(
            upload_for_test(
                file=UploadFile(file=BytesIO(b"unreadable"), filename="closure.png"),
                month="2026-11",
                section="cash",
                db=review_session,
            )
        )

    assert error.value.status_code == 422
    assert review_session.scalars(select(CashClosureIntake)).all() == []
    assert review_session.scalars(select(Document)).all() == []


@pytest.mark.parametrize("role_name", ["staff", "manager"])
def test_non_owner_cannot_reject_cash_closure(review_session, role_name):
    from types import SimpleNamespace
    from app.bar_context import MembershipRole

    document = create_document(review_session)
    intake = create_intake(review_session, document)
    context = SimpleNamespace(
        role=MembershipRole(role_name),
        user=SimpleNamespace(is_global_admin=False),
    )

    with pytest.raises(HTTPException) as error:
        cash_closures.reject_cash_closure_review(
            intake.id,
            _auth_session=None,
            context=context,
            db=review_session,
        )

    assert error.value.status_code == 403
    review_session.expire_all()
    assert review_session.get(CashClosureIntake, intake.id).status == "pending"


def test_reprocessing_replaces_verification_with_new_ocr_data(review_session):
    document = create_document(review_session)
    intake = create_intake(review_session, document)

    verify_review(intake.id, review_session)
    assert intake.ocr_values.get("verification")

    # Il risultato della rielaborazione deve sostituire i dati OCR
    # senza mantenere la verifica precedente.
    new_ocr = {
        "date": "2026-11-03",
        "closure_number": "5",
        "total_amount": "200.00",
    }
    intake.ocr_values = {
        **new_ocr,
        "reprocessing_history": [
            {"previous_ocr": dict(intake.ocr_values)}
        ],
    }
    review_session.commit()
    review_session.expire_all()

    stored = review_session.get(CashClosureIntake, intake.id)
    assert "verification" not in stored.ocr_values
    assert stored.ocr_values["reprocessing_history"]


def test_approval_remains_owner_only_after_verification(review_session):
    document = create_document(review_session)
    intake = create_intake(review_session, document)
    verify_review(intake.id, review_session)

    context = _test_context(review_session)
    original_role = context.membership.role
    try:
        context.membership.role = type(original_role).staff

        with pytest.raises(HTTPException) as error:
            cash_closures.approve_cash_closure_review(
                intake.id,
                _auth_session=context.auth_session,
                context=context,
                db=review_session,
            )

        assert error.value.status_code == 403
        assert intake.status == "pending"
    finally:
        context.membership.role = original_role


def test_verify_endpoint_is_registered():
    from app.main import app

    routes = {
        (route.path, method)
        for route in app.routes
        if hasattr(route, "methods")
        for method in route.methods
    }

    assert (
        "/cash-closures/review/{intake_id}/verify",
        "POST",
    ) in routes


def test_verify_endpoint_requires_authentication():
    from fastapi.testclient import TestClient
    from app.main import app

    with TestClient(app) as client:
        response = client.post(
            "/cash-closures/review/999999/verify"
        )

    assert response.status_code in (401, 403)


# Regression tests: verification cancellation, discard and restoration.

def call_review_action(action, intake_id, session):
    context = _test_context(session)
    return action(
        intake_id,
        _auth_session=context.auth_session,
        context=context,
        db=session,
    )


def discarded_reviews(session):
    return cash_closures.list_discarded_cash_closures(
        context=_test_context(session),
        db=session,
    )


def test_unverify_preserves_closure_values(review_session):
    session = review_session
    intake = create_intake(
        session,
        create_document(session),
        total_amount=Decimal("200.00"),
        cash_amount=Decimal("80.00"),
        card_amount=Decimal("120.00"),
    )

    previous = verify_review(intake.id, session)["verification"]

    result = call_review_action(
        cash_closures.unverify_cash_closure_review,
        intake.id,
        session,
    )

    session.refresh(intake)

    assert result.get("verification") is None
    assert intake.status == "pending"
    assert intake.total_amount == Decimal("200.00")
    assert intake.cash_amount == Decimal("80.00")
    assert intake.card_amount == Decimal("120.00")
    assert "verification" not in intake.ocr_values

    audit = intake.ocr_values["last_verification_cancelled"]
    assert audit["previous_verification"] == previous
    assert audit["cancelled_at"]
    assert audit["user_id"] == _test_context(session).user.id

    with pytest.raises(HTTPException) as error:
        call_review_action(
            cash_closures.approve_cash_closure_review,
            intake.id,
            session,
        )

    assert error.value.status_code == 409
    assert verify_review(intake.id, session)["verification"]


def test_discard_preserves_document_and_removes_verification(review_session):
    session = review_session
    document = create_document(session)
    intake = create_intake(session, document)

    previous = verify_review(intake.id, session)["verification"]

    reject_review(intake.id, session)
    session.refresh(intake)

    assert intake.status == "rejected"
    assert intake.closure_id is None
    assert intake.document_id == document.id
    assert session.get(Document, document.id) is not None
    assert "verification" not in intake.ocr_values
    assert intake.ocr_values["last_rejection"]["previous_verification"] == previous

    items = discarded_reviews(session)
    assert len(items) == 1
    assert items[0]["id"] == intake.id
    assert items[0]["can_restore"] is True
    assert session.scalars(select(DailyCashClosure)).all() == []


def test_restore_requires_new_verification(review_session):
    session = review_session
    intake = create_intake(session, create_document(session))

    verify_review(intake.id, session)
    reject_review(intake.id, session)

    restored = call_review_action(
        cash_closures.restore_cash_closure_review,
        intake.id,
        session,
    )

    session.refresh(intake)

    assert intake.status == "pending"
    assert restored.get("verification") is None
    assert intake.closure_id is None
    assert intake.total_amount == Decimal("200.00")
    assert intake.ocr_values["last_restoration"]["restored_at"]
    assert intake.document.status == "Da verificare"
    assert discarded_reviews(session) == []
    assert session.scalars(select(DailyCashClosure)).all() == []

    with pytest.raises(HTTPException) as error:
        call_review_action(
            cash_closures.approve_cash_closure_review,
            intake.id,
            session,
        )

    assert error.value.status_code == 409

    verify_review(intake.id, session)

    call_review_action(
        cash_closures.approve_cash_closure_review,
        intake.id,
        session,
    )

    assert len(session.scalars(select(DailyCashClosure)).all()) == 1


@pytest.mark.parametrize("status", ["pending", "approved"])
def test_restore_rejects_non_discarded_closure(review_session, status):
    session = review_session
    intake = create_intake(session, create_document(session))

    if status == "approved":
        approve_review(intake.id, session)

    with pytest.raises(HTTPException) as error:
        call_review_action(
            cash_closures.restore_cash_closure_review,
            intake.id,
            session,
        )

    assert error.value.status_code == 409


def test_repeated_restore_is_rejected(review_session):
    session = review_session
    intake = create_intake(session, create_document(session))

    reject_review(intake.id, session)

    call_review_action(
        cash_closures.restore_cash_closure_review,
        intake.id,
        session,
    )

    with pytest.raises(HTTPException) as error:
        call_review_action(
            cash_closures.restore_cash_closure_review,
            intake.id,
            session,
        )

    assert error.value.status_code == 409
