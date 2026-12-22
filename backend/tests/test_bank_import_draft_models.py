import pytest

from sqlalchemy import create_engine, event
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import (
    Base, Bar, User, Document,
    BankImportDraft, BankImportDraftRow,
)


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
            User(
                id=1,
                email="draft-test@example.test",
                password_hash="test-only",
            ),
        ])
        session.commit()
        yield session

    engine.dispose()


def make_draft(db, bar_id=1, status="pending", **overrides):
    document = Document(
        bar_id=bar_id,
        created_by_user_id=1,
        month="2026-07",
        original_filename="statement.pdf",
        stored_filename="statement.pdf",
        section="bank",
        document_type="PDF",
        category="Banca",
        result="Test",
        file_url="/uploads/documents/statement.pdf",
        preview_url="/uploads/documents/statement.pdf",
        status="Da verificare",
    )
    db.add(document)
    db.flush()

    values = dict(
        bar_id=bar_id,
        document_id=document.id,
        created_by_user_id=1,
        source_sha256="a" * 64,
        status=status,
        extraction_method="pdf_text",
    )
    values.update(overrides)

    draft = BankImportDraft(**values)
    db.add(draft)
    db.flush()
    return draft


def test_duplicate_pending_source_rejected(db):
    make_draft(db)
    with pytest.raises(IntegrityError):
        make_draft(db)


def test_confirmed_source_cannot_be_uploaded_again(db):
    make_draft(db, status="confirmed")
    with pytest.raises(IntegrityError):
        make_draft(db)


def test_same_source_allowed_in_different_bars(db):
    first = make_draft(db, bar_id=1)
    second = make_draft(db, bar_id=2)
    assert first.id != second.id
    db.commit()


@pytest.mark.parametrize("status", ["discarded", "failed"])
def test_source_can_be_reuploaded_after_inactive_draft(db, status):
    first = make_draft(db, status=status)
    second = make_draft(db)
    assert first.id != second.id
    db.commit()


@pytest.mark.parametrize("overrides", [
    {"status": "invalid"},
    {"version": 0},
    {"extraction_method": "invalid"},
])
def test_invalid_draft_constraints(db, overrides):
    with pytest.raises(IntegrityError):
        make_draft(db, **overrides)


def test_original_document_cannot_be_deleted(db):
    draft = make_draft(db)
    db.delete(draft.document)
    with pytest.raises(IntegrityError):
        db.flush()


def test_document_cannot_have_multiple_drafts(db):
    first = make_draft(db)

    with pytest.raises(IntegrityError):
        make_draft(
            db,
            document_id=first.document_id,
            source_sha256="b" * 64,
        )


def test_duplicate_row_position_rejected(db):
    draft = make_draft(db)

    db.add_all([
        BankImportDraftRow(draft_id=draft.id, position=1),
        BankImportDraftRow(draft_id=draft.id, position=1),
    ])

    with pytest.raises(IntegrityError):
        db.flush()


def test_invalid_row_position_rejected(db):
    draft = make_draft(db)

    db.add(
        BankImportDraftRow(draft_id=draft.id, position=0)
    )

    with pytest.raises(IntegrityError):
        db.flush()


def test_row_soft_delete_preserves_original_values(db):
    draft = make_draft(db)

    row = BankImportDraftRow(
        draft_id=draft.id,
        position=1,
        description="Original description",
        original_values={"description": "Original description"},
    )

    db.add(row)
    db.commit()

    row.description = "Corrected description"
    row.is_deleted = True
    db.commit()
    db.refresh(row)

    assert row.is_deleted
    assert row.description == "Corrected description"
    assert row.original_values == {
        "description": "Original description"
    }
