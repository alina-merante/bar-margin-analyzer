import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]

sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "backend/tests"))
sys.path.insert(0, str(ROOT / "acceptance-tests/fixtures"))

from sqlalchemy import text
from bank_test_database import get_bank_test_engine
from bank_pdf_support import (
    Col,
    build_page,
    generate_pdfs,
    node_available,
)


def generate(directory, token):
    assert re.fullmatch(r"[a-f0-9]{12}", token)
    assert node_available(), "Node.js o pdf-lib non disponibili"

    filename = f"AT-BANK-{token}.pdf"

    page = build_page(
        {
            "date": Col(40),
            "desc": Col(130),
            "debit": Col(420, "right"),
            "credit": Col(520, "right"),
        },
        [{
            "date": "Data contabile",
            "desc": "Descrizione",
            "debit": "Dare",
            "credit": "Avere",
        }],
        [
            {
                "date": "10/07/2026",
                "desc": f"Bonifico AT {token}",
                "debit": "100,00",
            },
            {
                "date": "11/07/2026",
                "desc": f"Incasso POS AT {token}",
                "credit": "250,00",
            },
        ],
    )

    generate_pdfs(
        {filename: [page]},
        Path(directory),
    )

    return {
        "filename": filename,
        "path": str(Path(directory) / filename),
    }


def snapshot(engine):
    with engine.connect() as conn:
        rows = conn.execute(text("""
            SELECT
                id, bar_id, date, description,
                amount, counterparty,
                document_id, category_id
            FROM transactions
            WHERE bar_id = 1
            ORDER BY id
        """)).mappings().all()

        return [dict(row) for row in rows]


def document(engine, document_id):
    with engine.connect() as conn:
        row = conn.execute(
            text("""
                SELECT
                    d.id,
                    d.bar_id,
                    d.original_filename,
                    d.stored_filename,
                    d.deleted_at,
                    d.deleted_by_user_id,
                    b.id AS draft_id,
                    b.status AS draft_status,
                    b.source_sha256,
                    b.document_deleted_at,
                    b.confirmation_result
                FROM documents d
                JOIN bank_import_drafts b
                    ON b.document_id = d.id
                WHERE d.id = :document_id
                  AND d.bar_id = 1
            """),
            {"document_id": int(document_id)},
        ).mappings().one()

        return dict(row)


if __name__ == "__main__":
    engine = get_bank_test_engine()

    try:
        action = sys.argv[1]

        if action == "generate":
            result = generate(sys.argv[2], sys.argv[3])

        elif action == "snapshot":
            result = snapshot(engine)

        elif action == "document":
            result = document(engine, sys.argv[2])

        else:
            raise ValueError("Azione fixture sconosciuta")

        print(json.dumps(result, default=str))

    finally:
        engine.dispose()
