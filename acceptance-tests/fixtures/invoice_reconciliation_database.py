"""Fixture sintetica per gli acceptance test di riconciliazione fatture.

Uso (da Node, via execFileSync):
  python invoice_reconciliation_database.py seed <token>
  python invoice_reconciliation_database.py snapshot <token>
  python invoice_reconciliation_database.py reset <token>

Ogni scrittura è limitata alle righe con prefisso AT-RECON-<token>.
Il profilo deve essere esplicitamente "integration" (database integration_ui_test).
"""

import json
import os
import re
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "acceptance-tests/fixtures"))

from sqlalchemy import create_engine, text  # noqa: E402
from bank_test_database import get_bank_test_engine  # noqa: E402

EXPECTED_DATABASE = "integration_ui_test"
# Porta esterna (URL SQLAlchemy) e porta interna del server PostgreSQL.
EXPECTED_EXTERNAL_PORT = 55440
EXPECTED_INTERNAL_PORT = 5432
TOKEN_RE = re.compile(r"[a-f0-9]{12}")

# Etichetta -> (totale fattura, importo movimento o None)
INVOICES = {
    "full": 1000,
    "partial": 800,
    "multi": 600,
    "double": 500,
    "second": 400,
    "over": 300,
    "unlink": 450,
    "persist": 700,
    "preserve": 350,
    "kpi": 250,
}

# Movimenti bancari sintetici: etichetta -> importo (negativo = uscita)
TRANSACTIONS = {
    "full": -1000,
    "partial": -500,
    "multi_1": -250,
    "multi_2": -200,
    "multi_3": -150,
    "double": -180,
    "over": -400,
    "unlink": -450,
    "persist": -700,
    "preserve": -350,
    "kpi": -250,
}


def _guard():
    """Verifica identità del database prima di qualsiasi accesso."""
    assert os.environ.get("BMA_TEST_PROFILE") == "integration", (
        "BMA_TEST_PROFILE deve essere 'integration'"
    )
    read_engine = get_bank_test_engine()
    url = read_engine.url
    assert url.database == EXPECTED_DATABASE, f"Database URL inatteso: {url.database}"
    assert url.port == EXPECTED_EXTERNAL_PORT, f"Porta esterna URL inattesa: {url.port}"

    write_engine = create_engine(url)
    with write_engine.connect() as conn:
        dbname, internal_port = conn.execute(
            text("SELECT current_database(), inet_server_port()")
        ).one()
    assert dbname == EXPECTED_DATABASE, f"Database inatteso: {dbname}"
    assert internal_port == EXPECTED_INTERNAL_PORT, (
        f"Porta interna server inattesa: {internal_port}"
    )
    read_engine.dispose()
    return write_engine


def _single_id(conn, sql, params, label):
    rows = conn.execute(text(sql), params).scalars().all()
    assert len(rows) == 1, f"{label}: attesa 1 riga, trovate {len(rows)}"
    return rows[0]


def _prefix(token):
    assert TOKEN_RE.fullmatch(token), "Token non valido"
    return f"AT-RECON-{token}"


def _bar_id(conn):
    return _single_id(
        conn,
        "SELECT id FROM bars WHERE name = :name",
        {"name": os.environ["BMA_TEST_BAR"]},
        "bar di test",
    )


def _exact_names(prefix):
    numbers = [f"{prefix}-{label}" for label in INVOICES]
    descriptions = [f"{prefix} {label} movimento" for label in TRANSACTIONS]
    return numbers, descriptions


def _find_scope(conn, prefix, bar_id):
    """Identificativi esatti delle fatture e dei movimenti sintetici nel bar di test."""
    numbers, descriptions = _exact_names(prefix)
    invoice_ids = conn.execute(
        text(
            """
            SELECT id FROM invoices
            WHERE bar_id = :bar_id AND invoice_number = ANY(:numbers)
            ORDER BY id
            """
        ),
        {"bar_id": bar_id, "numbers": numbers},
    ).scalars().all()
    transaction_ids = conn.execute(
        text(
            """
            SELECT id FROM transactions
            WHERE bar_id = :bar_id AND description = ANY(:descriptions)
            ORDER BY id
            """
        ),
        {"bar_id": bar_id, "descriptions": descriptions},
    ).scalars().all()
    return invoice_ids, transaction_ids


def _verify_scope(conn, prefix, bar_id):
    """Verifica che il perimetro sia esattamente quello sintetico, senza associazioni estranee.

    Solleva un'eccezione prima di qualsiasi cancellazione se il seed è incompleto
    o se esistono collegamenti con fatture, pagamenti o movimenti non generati dalla fixture.
    """
    numbers, descriptions = _exact_names(prefix)
    invoice_ids, transaction_ids = _find_scope(conn, prefix, bar_id)
    if len(invoice_ids) != len(numbers) or len(transaction_ids) != len(descriptions):
        raise RuntimeError("Seed incompleto o dati non attesi: cleanup annullato")

    payment_ids = conn.execute(
        text("SELECT id FROM payments WHERE transaction_id = ANY(:tx) ORDER BY id"),
        {"tx": transaction_ids},
    ).scalars().all()
    links = conn.execute(
        text(
            """
            SELECT id, invoice_id, payment_id FROM invoice_payment_links
            WHERE invoice_id = ANY(:inv) OR payment_id = ANY(:pay)
            ORDER BY id
            """
        ),
        {"inv": invoice_ids, "pay": payment_ids},
    ).mappings().all()

    foreign = [
        link for link in links
        if link["invoice_id"] not in invoice_ids or link["payment_id"] not in payment_ids
    ]
    if foreign:
        raise RuntimeError(
            f"Associazioni estranee alla fixture ({len(foreign)}): cleanup annullato"
        )

    return invoice_ids, transaction_ids, payment_ids, [link["id"] for link in links]


def _delete_ids(conn, table, ids):
    # Tabella sempre tra le costanti fisse qui sotto, mai input esterno.
    result = conn.execute(
        text(f"DELETE FROM {table} WHERE id = ANY(:ids)"),
        {"ids": ids},
    )
    assert result.rowcount == len(ids), (
        f"Eliminazione {table} inattesa: {result.rowcount}/{len(ids)}"
    )


def seed(token):
    prefix = _prefix(token)
    engine = _guard()
    today = date.today()
    bar_name = os.environ["BMA_TEST_BAR"]
    email = os.environ["BMA_TEST_EMAIL"].strip().lower()

    with engine.begin() as conn:
        bar_id = _single_id(
            conn,
            "SELECT id FROM bars WHERE name = :name",
            {"name": bar_name},
            "bar di test",
        )
        user_id = _single_id(
            conn,
            "SELECT id FROM users WHERE lower(email) = :email",
            {"email": email},
            "utente di test",
        )

        existing_invoices, existing_transactions = _find_scope(conn, prefix, bar_id)
        assert not existing_invoices and not existing_transactions, (
            "Dati sintetici già presenti: eseguire reset"
        )

        invoice_ids = {}
        for label, total in INVOICES.items():
            invoice_ids[label] = conn.execute(
                text(
                    """
                    INSERT INTO invoices
                        (bar_id, created_by_user_id, supplier, invoice_number,
                         issue_date, due_date, total, vat, status)
                    VALUES
                        (:bar_id, :user_id, :supplier, :number,
                         :issue, :due, :total, 0, 'pending')
                    RETURNING id
                    """
                ),
                {
                    "bar_id": bar_id,
                    "user_id": user_id,
                    "supplier": f"{prefix} {label}",
                    "number": f"{prefix}-{label}",
                    "issue": today,
                    "due": today,
                    "total": total,
                },
            ).scalar_one()

        transaction_ids = {}
        for label, amount in TRANSACTIONS.items():
            transaction_ids[label] = conn.execute(
                text(
                    """
                    INSERT INTO transactions
                        (bar_id, date, description, amount, counterparty)
                    VALUES
                        (:bar_id, :date, :description, :amount, :counterparty)
                    RETURNING id
                    """
                ),
                {
                    "bar_id": bar_id,
                    "date": today,
                    "description": f"{prefix} {label} movimento",
                    "amount": amount,
                    "counterparty": f"{prefix} controparte",
                },
            ).scalar_one()

    print(json.dumps({
        "prefix": prefix,
        "invoices": invoice_ids,
        "transactions": transaction_ids,
    }))


def snapshot(token):
    prefix = _prefix(token)
    engine = _guard()
    with engine.begin() as conn:
        conn.execute(text("SET TRANSACTION READ ONLY"))
        bar_id = _bar_id(conn)
        invoice_ids, transaction_ids = _find_scope(conn, prefix, bar_id)
        payment_ids = conn.execute(
            text("SELECT id FROM payments WHERE transaction_id = ANY(:tx) ORDER BY id"),
            {"tx": transaction_ids},
        ).scalars().all()
        transactions = [
            dict(row._mapping) for row in conn.execute(
                text(
                    """
                    SELECT id, date::text AS date, description,
                           amount::text AS amount, counterparty,
                           document_id, category_id
                    FROM transactions
                    WHERE id = ANY(:ids)
                    ORDER BY id
                    """
                ),
                {"ids": transaction_ids},
            )
        ]
        payments = [
            dict(row._mapping) for row in conn.execute(
                text(
                    """
                    SELECT id, transaction_id, amount::text AS amount
                    FROM payments
                    WHERE id = ANY(:ids)
                    ORDER BY id
                    """
                ),
                {"ids": payment_ids},
            )
        ]
        links = [
            dict(row._mapping) for row in conn.execute(
                text(
                    """
                    SELECT id, invoice_id, payment_id
                    FROM invoice_payment_links
                    WHERE invoice_id = ANY(:inv) OR payment_id = ANY(:pay)
                    ORDER BY id
                    """
                ),
                {"inv": invoice_ids, "pay": payment_ids},
            )
        ]
        invoices = [
            dict(row._mapping) for row in conn.execute(
                text(
                    """
                    SELECT id, invoice_number, status::text AS status,
                           total::text AS total
                    FROM invoices
                    WHERE id = ANY(:ids)
                    ORDER BY id
                    """
                ),
                {"ids": invoice_ids},
            )
        ]
    engine.dispose()
    print(json.dumps({
        "transactions": transactions,
        "payments": payments,
        "links": links,
        "invoices": invoices,
    }, default=str))


def reset(token):
    prefix = _prefix(token)
    engine = _guard()
    # Una sola transazione: qualsiasi errore annulla tutte le cancellazioni.
    with engine.begin() as conn:
        bar_id = _bar_id(conn)
        invoice_ids, transaction_ids, payment_ids, link_ids = _verify_scope(
            conn, prefix, bar_id
        )
        _delete_ids(conn, "invoice_payment_links", link_ids)
        _delete_ids(conn, "payments", payment_ids)
        _delete_ids(conn, "transactions", transaction_ids)
        _delete_ids(conn, "invoices", invoice_ids)
    engine.dispose()
    print(json.dumps({"reset": prefix}))


COMMANDS = {"seed": seed, "snapshot": snapshot, "reset": reset}

if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] not in COMMANDS:
        sys.exit("Uso: invoice_reconciliation_database.py seed|snapshot|reset <token>")
    COMMANDS[sys.argv[1]](sys.argv[2])
