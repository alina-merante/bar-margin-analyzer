import datetime as dt
from decimal import Decimal

import pytest

from sqlalchemy import create_engine, event
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import (
    Base, Bar, User, Document,
    SalesImport, SalesImportDraft, SalesImportLine, SalesImportOverlapDecision,
)


NOW = dt.datetime(2026, 7, 1, tzinfo=dt.timezone.utc)
SOURCE = "a" * 64


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:")

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _):
        connection.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)

    with Session(engine) as session:
        session.add_all([
            Bar(id=1, name="Test Bar A"),
            Bar(id=2, name="Test Bar B"),
            User(id=1, email="plu-test@example.test", password_hash="test-only"),
        ])
        session.commit()
        yield session

    engine.dispose()


def make_document(db, bar_id):
    document = Document(
        bar_id=bar_id,
        created_by_user_id=1,
        month="2026-07",
        original_filename="plu.pdf",
        stored_filename="plu.pdf",
        section="sales",
        document_type="PDF",
        category="Vendite",
        result="Test",
        file_url="/uploads/documents/plu.pdf",
        preview_url="/uploads/documents/plu.pdf",
        status="Da verificare",
    )
    db.add(document)
    db.flush()
    return document


def make_draft(db, bar_id=1, status="pending", **overrides):
    document = make_document(db, bar_id)
    values = dict(
        bar_id=bar_id,
        document_id=document.id,
        created_by_user_id=1,
        source_sha256=SOURCE,
        status=status,
        extraction_method="pdf_text",
        extraction_status="complete",
    )
    if status == "confirmed":
        values["confirmed_at"] = NOW
    if status == "discarded":
        values["discarded_at"] = NOW
    values.update(overrides)
    draft = SalesImportDraft(**values)
    db.add(draft)
    db.flush()
    return draft


def make_import(db, draft, **overrides):
    values = dict(
        bar_id=draft.bar_id,
        draft_id=draft.id,
        document_id=draft.document_id,
        source_sha256=draft.source_sha256,
        source_filename="plu.pdf",
        status="active",
        confirmed_at=NOW,
        confirmed_by_user_id=1,
    )
    values.update(overrides)
    sales_import = SalesImport(**values)
    db.add(sales_import)
    db.flush()
    return sales_import


def make_line(db, sales_import, position=1, **overrides):
    values = dict(
        bar_id=sales_import.bar_id,
        import_id=sales_import.id,
        position=position,
        granularity="day",
        sale_date=dt.date(2026, 7, 1),
        product_name="Spritz",
        quantity=Decimal("2"),
        total=Decimal("10.00"),
        original_values={},
    )
    values.update(overrides)
    line = SalesImportLine(**values)
    db.add(line)
    db.flush()
    return line


def test_pending_source_rejected_twice(db):
    make_draft(db)
    with pytest.raises(IntegrityError):
        make_draft(db)


def test_confirmed_source_blocks_new_draft_even_after_document_deleted(db):
    make_draft(db, status="confirmed", document_deleted_at=NOW)
    with pytest.raises(IntegrityError):
        make_draft(db)


def test_pending_draft_with_deleted_document_releases_source(db):
    make_draft(db, document_deleted_at=NOW)
    make_draft(db)
    db.commit()


@pytest.mark.parametrize("status", ["discarded", "failed", "voided"])
def test_inactive_draft_releases_source(db, status):
    first = make_draft(db, status=status)
    second = make_draft(db)
    assert first.id != second.id
    db.commit()


def test_same_source_allowed_in_different_bars(db):
    first = make_draft(db, bar_id=1)
    second = make_draft(db, bar_id=2)
    assert first.id != second.id
    db.commit()


def test_only_one_active_import_per_source_and_bar(db):
    first = make_draft(db, status="confirmed")
    make_import(db, first)

    second = make_draft(db, status="discarded")
    with pytest.raises(IntegrityError):
        make_import(db, second)


def test_identical_lines_are_kept_when_positions_differ(db):
    draft = make_draft(db, status="confirmed")
    sales_import = make_import(db, draft)

    make_line(db, sales_import, position=1)
    make_line(db, sales_import, position=2)
    db.commit()

    assert db.query(SalesImportLine).count() == 2


def test_duplicate_line_position_rejected(db):
    draft = make_draft(db, status="confirmed")
    sales_import = make_import(db, draft)

    make_line(db, sales_import, position=1)
    with pytest.raises(IntegrityError):
        make_line(db, sales_import, position=1)


@pytest.mark.parametrize("overrides", [
    {"granularity": "day", "sale_date": None},
    {"granularity": "day", "sale_date": None,
     "period_start": dt.date(2026, 7, 1), "period_end": dt.date(2026, 7, 31)},
    {"granularity": "period", "sale_date": dt.date(2026, 7, 1),
     "period_start": dt.date(2026, 7, 1), "period_end": dt.date(2026, 7, 31)},
    {"granularity": "period", "sale_date": None,
     "period_start": dt.date(2026, 7, 31), "period_end": dt.date(2026, 7, 1)},
    {"granularity": "period", "sale_date": None,
     "period_start": dt.date(2026, 7, 1), "period_end": None},
])
def test_invalid_time_scope_rejected(db, overrides):
    draft = make_draft(db, status="confirmed")
    sales_import = make_import(db, draft)

    with pytest.raises(IntegrityError):
        make_line(db, sales_import, **overrides)


def test_monthly_period_line_has_no_invented_day(db):
    draft = make_draft(db, status="confirmed")
    sales_import = make_import(db, draft)

    line = make_line(
        db, sales_import,
        granularity="period",
        sale_date=None,
        period_start=dt.date(2026, 7, 1),
        period_end=dt.date(2026, 7, 31),
        total=None,
    )
    db.commit()

    db.expire_all()
    assert line.sale_date is None
    assert line.total is None


def test_fractional_quantity_keeps_four_decimals(db):
    draft = make_draft(db, status="confirmed")
    sales_import = make_import(db, draft)

    line = make_line(db, sales_import, quantity=Decimal("0.1250"))
    db.commit()

    db.expire_all()
    assert line.quantity == Decimal("0.1250")


def test_line_must_belong_to_import_bar(db):
    draft = make_draft(db, bar_id=1, status="confirmed")
    sales_import = make_import(db, draft)

    with pytest.raises(IntegrityError):
        make_line(db, sales_import, bar_id=2)


def test_import_must_reference_draft_of_same_bar(db):
    draft = make_draft(db, bar_id=1, status="confirmed")

    with pytest.raises(IntegrityError):
        make_import(db, draft, bar_id=2)


def test_overlap_decision_must_reference_import_of_same_bar(db):
    draft = make_draft(db, bar_id=1)
    other_draft = make_draft(db, bar_id=2, status="confirmed")
    other_import = make_import(db, other_draft)

    db.add(SalesImportOverlapDecision(
        bar_id=1,
        draft_id=draft.id,
        conflicting_import_id=other_import.id,
        draft_version=1,
        decision="replace_conflicting_import",
        decided_by_user_id=1,
        decided_at=NOW,
    ))
    with pytest.raises(IntegrityError):
        db.flush()


def test_overlap_decision_rejects_acknowledgement_only(db):
    draft = make_draft(db, status="confirmed")
    sales_import = make_import(db, draft)

    db.add(SalesImportOverlapDecision(
        bar_id=1,
        draft_id=draft.id,
        conflicting_import_id=sales_import.id,
        draft_version=1,
        decision="acknowledged",
        decided_by_user_id=1,
        decided_at=NOW,
    ))
    with pytest.raises(IntegrityError):
        db.flush()
