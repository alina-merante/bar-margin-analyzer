from decimal import Decimal

import pytest
from sqlalchemy import select, func

from app.models import (
    BankImportDraft,
    Document,
    Transaction,
)
from app.routers import bank_imports

from test_documents_cash_month import (
    authenticated_bank_import_environment,
    ALLOWED_ORIGIN,
)
from bank_pdf_support import Col, build_page, generate_pdfs


BASE = "/bank-imports/drafts"


@pytest.fixture
def env(authenticated_bank_import_environment, tmp_path, monkeypatch):
    client, factory, csrf, bar_id = authenticated_bank_import_environment

    client.app.include_router(bank_imports.router)

    directory = tmp_path / "bank-pdf-uploads"
    directory.mkdir()

    monkeypatch.setattr(
        bank_imports.config,
        "ensure_upload_dirs",
        lambda: None,
    )
    monkeypatch.setattr(
        bank_imports.config,
        "get_document_path",
        lambda filename: str(directory / filename),
    )
    monkeypatch.setattr(
        bank_imports.config,
        "get_document_url",
        lambda filename: f"/uploads/documents/{filename}",
    )

    headers = {
        "Origin": ALLOWED_ORIGIN,
        "X-CSRF-Token": csrf,
    }

    return client, factory, headers, bar_id, directory


@pytest.fixture
def pdf_content(tmp_path):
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
                "desc": "Bonifico Fornitore",
                "debit": "100,00",
            },
            {
                "date": "11/07/2026",
                "desc": "Incasso POS",
                "credit": "250,00",
            },
        ],
    )

    return generate_pdfs(
        {"statement.pdf": [page]},
        tmp_path / "pdf-fixtures",
    )["statement.pdf"]


def upload(env, content, filename="statement.pdf"):
    client, _, headers, _, _ = env

    return client.post(
        BASE,
        headers=headers,
        files={"file": (filename, content, "application/pdf")},
        data={"month": "2026-07"},
    )


def create_draft(env, content):
    response = upload(env, content)
    assert response.status_code == 201, response.text

    draft = response.json()
    assert draft["status"] == "pending"
    assert draft["version"] == 1
    assert len(draft["rows"]) == 2, draft

    return draft


def transaction_count(env):
    _, factory, _, bar_id, _ = env

    with factory() as db:
        return db.scalar(
            select(func.count(Transaction.id)).where(
                Transaction.bar_id == bar_id
            )
        )


def test_upload_preserves_original_without_importing(env, pdf_content):
    client, factory, _, _, directory = env

    draft = create_draft(env, pdf_content)

    assert transaction_count(env) == 0

    with factory() as db:
        document = db.get(Document, draft["document"]["id"])
        assert (directory / document.stored_filename).read_bytes() == pdf_content

    response = client.get(f"{BASE}/{draft['id']}")
    assert response.status_code == 200, response.text
    assert response.json()["duplicate_candidates"] == {}

    response = client.get(BASE)
    assert response.status_code == 200, response.text
    assert draft["id"] in [
        item["id"] for item in response.json()["items"]
    ]


def test_identical_pdf_rejected(env, pdf_content):
    create_draft(env, pdf_content)

    response = upload(env, pdf_content, "renamed.pdf")
    assert response.status_code == 409, response.text

    _, factory, _, _, directory = env

    with factory() as db:
        assert db.scalar(select(func.count(BankImportDraft.id))) == 1
        assert db.scalar(select(func.count(Document.id))) == 1

    assert len(list(directory.iterdir())) == 1
    assert transaction_count(env) == 0


def test_invalid_pdf_rejected(env):
    response = upload(env, b"not a valid PDF")

    assert response.status_code in {400, 422}, response.text

    _, factory, _, _, directory = env

    with factory() as db:
        assert db.scalar(select(func.count(BankImportDraft.id))) == 0
        assert db.scalar(select(func.count(Document.id))) == 0

    assert not list(directory.iterdir())
    assert transaction_count(env) == 0


def test_edit_add_delete_and_version_conflict(env, pdf_content):
    client, _, headers, _, _ = env

    draft = create_draft(env, pdf_content)
    url = f"{BASE}/{draft['id']}"
    row = draft["rows"][0]
    row_url = f"{url}/rows/{row['id']}"

    response = client.patch(
        row_url,
        headers=headers,
        json={"version": 1, "amount": "-120.00"},
    )
    assert response.status_code == 200, response.text

    updated = response.json()
    assert updated["version"] == 2
    assert Decimal(updated["rows"][0]["amount"]) == Decimal("-120.00")
    assert updated["rows"][0]["original_values"] == row["original_values"]

    response = client.patch(
        row_url,
        headers=headers,
        json={"version": 1, "amount": "-130.00"},
    )
    assert response.status_code == 409

    response = client.post(
        f"{url}/rows",
        headers=headers,
        json={
            "version": 2,
            "booking_date": "2026-07-12",
            "description": "Movimento manuale",
            "amount": "35.00",
        },
    )
    assert response.status_code == 201, response.text

    updated = response.json()
    assert updated["version"] == 3
    assert len(updated["rows"]) == 3

    response = client.post(
        f"{row_url}/delete",
        headers=headers,
        json={"version": 3},
    )
    assert response.status_code == 200, response.text

    updated = response.json()
    assert updated["version"] == 4
    assert updated["rows"][0]["is_deleted"] is True
    assert updated["rows"][0]["original_values"] == row["original_values"]
    assert transaction_count(env) == 0


def test_confirmation_and_idempotency(env, pdf_content):
    client, factory, headers, bar_id, _ = env

    draft = create_draft(env, pdf_content)
    url = f"{BASE}/{draft['id']}/confirm"

    response = client.post(
        url,
        headers=headers,
        json={"version": 1},
    )
    assert response.status_code == 422
    assert transaction_count(env) == 0

    payload = {
        "version": 1,
        "review_acknowledged": True,
    }

    response = client.post(url, headers=headers, json=payload)
    assert response.status_code == 200, response.text

    confirmed = response.json()
    assert confirmed["status"] == "confirmed"
    assert confirmed["version"] == 2
    assert confirmed["confirmation_result"]["imported_rows"] == 2
    assert confirmed["confirmation_result"]["skipped_rows"] == 0

    assert transaction_count(env) == 2

    with factory() as db:
        transactions = db.scalars(
            select(Transaction).where(Transaction.bar_id == bar_id)
        ).all()

        assert sorted(t.amount for t in transactions) == [
            Decimal("-100.00"),
            Decimal("250.00"),
        ]

        assert all(
            t.document_id == draft["document"]["id"]
            for t in transactions
        )

    response = client.post(url, headers=headers, json=payload)
    assert response.status_code == 200, response.text
    assert transaction_count(env) == 2

    assert upload(env, pdf_content).status_code == 409


def test_discard_preserves_original_and_allows_retry(env, pdf_content):
    client, factory, headers, _, directory = env

    draft = create_draft(env, pdf_content)
    url = f"{BASE}/{draft['id']}"

    response = client.post(
        f"{url}/discard",
        headers=headers,
        json={"version": 1, "reason": "Documento da sostituire"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "discarded"

    with factory() as db:
        stored = db.get(BankImportDraft, draft["id"])
        assert stored.discard_reason == "Documento da sostituire"
        assert (
            directory / stored.document.stored_filename
        ).read_bytes() == pdf_content

    response = client.post(
        f"{url}/confirm",
        headers=headers,
        json={"version": 2, "review_acknowledged": True},
    )
    assert response.status_code == 409

    retry = create_draft(env, pdf_content)
    assert retry["id"] != draft["id"]
    assert transaction_count(env) == 0


def seed_existing_transaction(env, row):
    import datetime as dt

    _, factory, _, bar_id, _ = env

    with factory() as db:
        db.add(Transaction(
            bar_id=bar_id,
            date=dt.date.fromisoformat(row["booking_date"]),
            description=row["description"],
            amount=Decimal(row["amount"]),
            counterparty=bank_imports.extract_counterparty(
                row["description"]
            ),
        ))
        db.commit()


@pytest.mark.parametrize(
    "existing_indices,force_indices,expected_imported,expected_skipped",
    [
        ([0], [], 1, 1),
        ([0, 1], [], 0, 2),
        ([0], [0], 2, 0),
        ([0, 1], [0], 1, 1),
        ([0, 1], [0, 1], 2, 0),
    ],
)
def test_duplicate_confirmation(
    env,
    pdf_content,
    existing_indices,
    force_indices,
    expected_imported,
    expected_skipped,
):
    client, _, headers, _, _ = env
    draft = create_draft(env, pdf_content)
    url = f"{BASE}/{draft['id']}"

    for index in existing_indices:
        seed_existing_transaction(env, draft["rows"][index])

    response = client.get(url)
    assert response.status_code == 200, response.text

    candidates = response.json()["duplicate_candidates"]

    assert candidates == {
        str(draft["rows"][index]["id"]): 1
        for index in existing_indices
    }

    response = client.post(
        f"{url}/confirm",
        headers=headers,
        json={
            "version": draft["version"],
            "review_acknowledged": True,
            "duplicate_candidates_seen": candidates,
            "force_import_row_ids": [
                draft["rows"][index]["id"]
                for index in force_indices
            ],
        },
    )

    assert response.status_code == 200, response.text

    result = response.json()["confirmation_result"]

    assert result["imported_rows"] == expected_imported
    assert result["skipped_rows"] == expected_skipped

    assert transaction_count(env) == (
        len(existing_indices) + expected_imported
    )


def test_duplicate_snapshot_changed(env, pdf_content):
    client, _, headers, _, _ = env
    draft = create_draft(env, pdf_content)
    url = f"{BASE}/{draft['id']}"

    snapshot = client.get(url).json()["duplicate_candidates"]
    assert snapshot == {}

    seed_existing_transaction(env, draft["rows"][0])

    response = client.post(
        f"{url}/confirm",
        headers=headers,
        json={
            "version": 1,
            "review_acknowledged": True,
            "duplicate_candidates_seen": snapshot,
        },
    )

    assert response.status_code == 409, response.text
    assert transaction_count(env) == 1
    assert client.get(url).json()["status"] == "pending"


def test_invalid_forced_duplicate_rejected(env, pdf_content):
    client, _, headers, _, _ = env
    draft = create_draft(env, pdf_content)

    response = client.post(
        f"{BASE}/{draft['id']}/confirm",
        headers=headers,
        json={
            "version": 1,
            "review_acknowledged": True,
            "force_import_row_ids": [draft["rows"][0]["id"]],
        },
    )

    assert response.status_code == 422, response.text
    assert transaction_count(env) == 0


@pytest.mark.parametrize("force_distinct", [False, True])
def test_identical_occurrences_in_same_pdf(
    env, pdf_content, force_distinct
):
    client, _, headers, _, _ = env
    draft = create_draft(env, pdf_content)
    url = f"{BASE}/{draft['id']}"
    original = draft["rows"][0]

    seed_existing_transaction(env, original)

    response = client.post(
        f"{url}/rows",
        headers=headers,
        json={
            "version": 1,
            "booking_date": original["booking_date"],
            "description": original["description"],
            "amount": original["amount"],
        },
    )
    assert response.status_code == 201, response.text

    updated = response.json()
    candidates = client.get(url).json()["duplicate_candidates"]

    assert len(candidates) == 2

    response = client.post(
        f"{url}/confirm",
        headers=headers,
        json={
            "version": updated["version"],
            "review_acknowledged": True,
            "duplicate_candidates_seen": candidates,
            "force_import_row_ids": (
                [original["id"]] if force_distinct else []
            ),
        },
    )

    assert response.status_code == 200, response.text
    result = response.json()["confirmation_result"]

    assert result["imported_rows"] == 2
    assert result["skipped_rows"] == 1
    assert transaction_count(env) == 3


def test_csv_then_pdf_deduplication(env, pdf_content):
    from test_documents_cash_month import post_bank_csv

    client, _, headers, _, _ = env
    draft = create_draft(env, pdf_content)
    row = draft["rows"][0]

    import csv
    from io import StringIO

    buffer = StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["date", "description", "amount"])
    writer.writerow([
        row["booking_date"],
        row["description"],
        row["amount"],
    ])

    response = post_bank_csv(
        client,
        headers["X-CSRF-Token"],
        "statement.csv",
        buffer.getvalue().encode(),
        data={"month": "2026-07"},
    )

    assert response.status_code == 200, response.text
    assert transaction_count(env) == 1

    url = f"{BASE}/{draft['id']}"
    candidates = client.get(url).json()["duplicate_candidates"]

    assert candidates == {str(row["id"]): 1}

    response = client.post(
        f"{url}/confirm",
        headers=headers,
        json={
            "version": 1,
            "review_acknowledged": True,
            "duplicate_candidates_seen": candidates,
        },
    )

    assert response.status_code == 200, response.text

    result = response.json()["confirmation_result"]
    assert result["imported_rows"] == 1
    assert result["skipped_rows"] == 1
    assert transaction_count(env) == 2


def test_cross_bar_draft_isolation(protected_env, pdf_content):
    env = protected_env
    from app.models import Bar, User, UserBarMembership, MembershipRole
    from test_operational_tenant_scope import select_bar

    client, factory, headers, bar_id, _ = env

    draft = create_draft(env, pdf_content)
    file_url = draft["document"]["file_url"]

    response = client.get(file_url)
    assert response.status_code == 200
    assert response.content == pdf_content

    url = f"{BASE}/{draft['id']}"
    row_url = f"{url}/rows/{draft['rows'][0]['id']}"

    with factory() as db:
        owner = db.scalar(
            select(User).where(
                User.email == "bank-import@example.test"
            )
        )

        second_bar = Bar(name="Second test bar")
        db.add(second_bar)
        db.flush()

        db.add(UserBarMembership(
            user_id=owner.id,
            bar_id=second_bar.id,
            role=MembershipRole.owner,
        ))

        second_bar_id = second_bar.id
        db.commit()

    csrf = headers["X-CSRF-Token"]

    assert select_bar(
        client, second_bar_id, csrf
    ).status_code == 200

    assert client.get(BASE).json()["items"] == []
    assert client.get(url).status_code == 404
    assert client.get(file_url).status_code == 404

    requests = [
        ("PATCH", row_url, {
            "version": 1,
            "amount": "-999.00",
        }),
        ("POST", f"{url}/rows", {
            "version": 1,
            "booking_date": "2026-07-12",
            "description": "Unauthorized row",
            "amount": "10.00",
        }),
        ("POST", f"{row_url}/delete", {
            "version": 1,
        }),
        ("POST", f"{url}/confirm", {
            "version": 1,
            "review_acknowledged": True,
        }),
        ("POST", f"{url}/discard", {
            "version": 1,
            "reason": "Unauthorized discard",
        }),
    ]

    for method, path, payload in requests:
        response = client.request(
            method,
            path,
            headers=headers,
            json=payload,
        )
        assert response.status_code == 404, (
            method, path, response.text
        )

    # Lo stesso PDF può essere importato in un altro bar.
    second_draft = create_draft(env, pdf_content)
    assert second_draft["id"] != draft["id"]

    second_file_url = second_draft["document"]["file_url"]
    assert second_file_url != file_url

    response = client.get(second_file_url)
    assert response.status_code == 200
    assert response.content == pdf_content

    assert client.get(file_url).status_code == 404

    assert select_bar(
        client, bar_id, csrf
    ).status_code == 200

    response = client.get(url)
    assert response.status_code == 200

    original = response.json()
    assert original["status"] == "pending"
    assert original["version"] == 1
    assert original["rows"] == draft["rows"]

    assert client.get(
        f"{BASE}/{second_draft['id']}"
    ).status_code == 404

    assert client.get(second_file_url).status_code == 404

    response = client.get(file_url)
    assert response.status_code == 200
    assert response.content == pdf_content

    assert transaction_count(env) == 0


def test_mutations_require_csrf(env, pdf_content):
    client, _, _, _, _ = env

    draft = create_draft(env, pdf_content)
    url = f"{BASE}/{draft['id']}"
    row_url = f"{url}/rows/{draft['rows'][0]['id']}"

    headers = {"Origin": ALLOWED_ORIGIN}

    response = client.post(
        BASE,
        headers=headers,
        files={
            "file": (
                "statement.pdf",
                pdf_content,
                "application/pdf",
            )
        },
        data={"month": "2026-07"},
    )
    assert response.status_code == 403, response.text

    requests = [
        ("PATCH", row_url, {
            "version": 1,
            "amount": "-999.00",
        }),
        ("POST", f"{url}/rows", {
            "version": 1,
            "booking_date": "2026-07-12",
            "description": "Unauthorized row",
            "amount": "10.00",
        }),
        ("POST", f"{row_url}/delete", {
            "version": 1,
        }),
        ("POST", f"{url}/confirm", {
            "version": 1,
            "review_acknowledged": True,
        }),
        ("POST", f"{url}/discard", {
            "version": 1,
            "reason": "Unauthorized discard",
        }),
    ]

    for method, path, payload in requests:
        response = client.request(
            method,
            path,
            headers=headers,
            json=payload,
        )
        assert response.status_code == 403, (
            method, path, response.text
        )

    current = client.get(url).json()

    assert current["version"] == 1
    assert current["status"] == "pending"
    assert current["rows"] == draft["rows"]
    assert transaction_count(env) == 0


def test_unauthenticated_access_rejected(env, pdf_content):
    from fastapi.testclient import TestClient

    client, _, _, _, _ = env
    draft = create_draft(env, pdf_content)

    with TestClient(client.app) as anonymous:
        assert anonymous.get(BASE).status_code == 401
        assert anonymous.get(
            f"{BASE}/{draft['id']}"
        ).status_code == 401


def create_staff(env, permissions):
    from app.models import User, UserBarMembership, MembershipRole
    from app.models.membership_permission import MembershipPermission
    from app.security import hash_password
    from test_documents_cash_month import TEST_PASSWORD

    _, factory, _, bar_id, _ = env

    with factory() as db:
        user = User(
            email="bank-staff@example.test",
            password_hash=hash_password(TEST_PASSWORD),
        )
        db.add(user)
        db.flush()

        membership = UserBarMembership(
            user_id=user.id,
            bar_id=bar_id,
            role=MembershipRole.staff,
        )
        db.add(membership)
        db.flush()

        for permission in permissions:
            db.add(MembershipPermission(
                membership_id=membership.id,
                permission=permission,
            ))

        db.commit()


def staff_login(env):
    from test_operational_tenant_scope import login, select_bar

    client, factory, _, bar_id, directory = env

    client.cookies.clear()
    client.headers.pop("X-Expected-Bar-ID", None)
    client.headers.pop("X-Expected-Session-ID", None)

    csrf = login(client, "bank-staff@example.test")
    assert select_bar(client, bar_id, csrf).status_code == 200

    return client, factory, {
        "Origin": ALLOWED_ORIGIN,
        "X-CSRF-Token": csrf,
    }, bar_id, directory


@pytest.mark.parametrize(
    "permissions,read_status,upload_status,edit_status,review_status",
    [
        ([], 403, 403, 403, 403),
        (["documents.view_all"], 200, 403, 403, 403),
        (["documents.upload"], 403, 403, 403, 403),
        (
            ["documents.view_all", "documents.upload"],
            200, 409, 403, 403,
        ),
        (
            ["documents.view_all", "documents.edit"],
            200, 403, 200, 403,
        ),
        (
            ["documents.view_all", "documents.review"],
            200, 403, 403, 200,
        ),
        (
            [
                "documents.view_all",
                "documents.upload",
                "documents.edit",
                "documents.review",
            ],
            200, 409, 200, 200,
        ),
    ],
)
def test_staff_permission_matrix(
    env,
    pdf_content,
    permissions,
    read_status,
    upload_status,
    edit_status,
    review_status,
):
    draft = create_draft(env, pdf_content)
    create_staff(env, permissions)

    staff = staff_login(env)
    client, _, headers, _, _ = staff

    url = f"{BASE}/{draft['id']}"
    row_url = f"{url}/rows/{draft['rows'][0]['id']}"

    assert client.get(BASE).status_code == read_status
    assert client.get(url).status_code == read_status

    response = upload(staff, pdf_content)
    assert response.status_code == upload_status, response.text

    response = client.patch(
        row_url,
        headers=headers,
        json={"version": 1, "amount": "-120.00"},
    )
    assert response.status_code == edit_status, response.text

    version = 2 if edit_status == 200 else 1

    response = client.post(
        f"{url}/confirm",
        headers=headers,
        json={
            "version": version,
            "review_acknowledged": True,
        },
    )
    assert response.status_code == review_status, response.text

    assert transaction_count(env) == (
        2 if review_status == 200 else 0
    )


def test_staff_view_own_scope(env, pdf_content):
    owner_draft = create_draft(env, pdf_content)

    create_staff(env, [
        "documents.view_own",
        "documents.upload",
        "documents.edit",
        "documents.review",
    ])

    staff = staff_login(env)
    client, factory, headers, _, _ = staff

    owner_url = f"{BASE}/{owner_draft['id']}"

    assert client.get(BASE).json()["items"] == []
    assert client.get(owner_url).status_code == 404

    response = client.patch(
        f"{owner_url}/rows/{owner_draft['rows'][0]['id']}",
        headers=headers,
        json={"version": 1, "amount": "-999.00"},
    )
    assert response.status_code == 404

    for action, payload in [
        ("confirm", {
            "version": 1,
            "review_acknowledged": True,
        }),
        ("discard", {
            "version": 1,
            "reason": "Unauthorized",
        }),
    ]:
        response = client.post(
            f"{owner_url}/{action}",
            headers=headers,
            json=payload,
        )
        assert response.status_code == 404

    # PDF valido con hash differente.
    own_draft = create_draft(staff, pdf_content + b"\n")

    assert own_draft["id"] != owner_draft["id"]

    items = client.get(BASE).json()["items"]
    assert [item["id"] for item in items] == [own_draft["id"]]

    own_url = f"{BASE}/{own_draft['id']}"

    assert client.get(own_url).status_code == 200

    response = client.patch(
        f"{own_url}/rows/{own_draft['rows'][0]['id']}",
        headers=headers,
        json={"version": 1, "amount": "-120.00"},
    )
    assert response.status_code == 200, response.text

    response = client.post(
        f"{own_url}/confirm",
        headers=headers,
        json={
            "version": 2,
            "review_acknowledged": True,
        },
    )
    assert response.status_code == 200, response.text

    with factory() as db:
        original = db.get(BankImportDraft, owner_draft["id"])
        assert original.status == "pending"
        assert original.version == 1

    assert transaction_count(env) == 2


from bank_pdf_documents import bank_pdfs


def test_review_balance_matches_original(env, bank_pdfs):
    response = upload(env, bank_pdfs["a_dare_avere.pdf"])
    assert response.status_code == 201, response.text

    draft = response.json()
    check = draft["review_balance_check"]

    assert check["status"] == "ok"
    assert check["totals_status"] == "ok"
    assert Decimal(check["calculated_closing"]) == Decimal("2434.94")
    assert Decimal(check["difference"]) == 0
    assert check["active_rows"] == 5
    assert check["incomplete_rows"] == 0
    assert transaction_count(env) == 0


def test_review_balance_recalculates_after_edit(env, bank_pdfs):
    client, _, headers, _, _ = env

    response = upload(env, bank_pdfs["a_dare_avere.pdf"])
    assert response.status_code == 201, response.text

    draft = response.json()
    original_metadata = draft["extraction_metadata"]
    url = f"{BASE}/{draft['id']}"
    row = draft["rows"][0]
    row_url = f"{url}/rows/{row['id']}"

    response = client.patch(
        row_url,
        headers=headers,
        json={"version": 1, "amount": "-20.50"},
    )
    assert response.status_code == 200, response.text

    updated = response.json()
    check = updated["review_balance_check"]

    assert check["status"] == "mismatch"
    assert check["totals_status"] == "mismatch"
    assert Decimal(check["difference"]) == Decimal("100.00")
    assert Decimal(check["calculated_closing"]) == Decimal("2534.94")
    assert updated["extraction_metadata"] == original_metadata

    response = client.patch(
        row_url,
        headers=headers,
        json={"version": 2, "amount": "-120.50"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["review_balance_check"]["status"] == "ok"

    response = client.get(url)
    assert response.status_code == 200
    assert response.json()["review_balance_check"]["status"] == "ok"
    assert transaction_count(env) == 0


def test_review_balance_recalculates_after_add_and_delete(env, bank_pdfs):
    client, _, headers, _, _ = env

    response = upload(env, bank_pdfs["a_dare_avere.pdf"])
    assert response.status_code == 201, response.text

    draft = response.json()
    url = f"{BASE}/{draft['id']}"

    response = client.post(
        f"{url}/rows",
        headers=headers,
        json={
            "version": 1,
            "booking_date": "2026-01-21",
            "description": "Movimento manuale",
            "amount": "50.00",
        },
    )
    assert response.status_code == 201, response.text

    updated = response.json()
    check = updated["review_balance_check"]

    assert check["status"] == "mismatch"
    assert Decimal(check["difference"]) == Decimal("50.00")
    assert check["active_rows"] == 6

    row_id = updated["rows"][-1]["id"]

    response = client.post(
        f"{url}/rows/{row_id}/delete",
        headers=headers,
        json={"version": 2},
    )
    assert response.status_code == 200, response.text

    check = response.json()["review_balance_check"]

    assert check["status"] == "ok"
    assert check["totals_status"] == "ok"
    assert Decimal(check["difference"]) == 0
    assert check["active_rows"] == 5
    assert transaction_count(env) == 0


def test_review_balance_unavailable_without_balances_or_complete_rows(
    env, pdf_content
):
    client, _, headers, _, _ = env

    draft = create_draft(env, pdf_content)
    check = draft["review_balance_check"]

    assert check["status"] == "not_available"
    assert check["calculated_closing"] is None
    assert Decimal(check["actual"]) == Decimal("150.00")
    assert check["incomplete_rows"] == 0

    row_id = draft["rows"][0]["id"]

    response = client.patch(
        f"{BASE}/{draft['id']}/rows/{row_id}",
        headers=headers,
        json={"version": 1, "amount": None},
    )
    assert response.status_code == 200, response.text

    check = response.json()["review_balance_check"]

    assert check["status"] == "not_available"
    assert check["incomplete_rows"] == 1
    assert transaction_count(env) == 0


def test_review_running_balances_original(env, bank_pdfs):
    response = upload(env, bank_pdfs["a_dare_avere.pdf"])
    assert response.status_code == 201, response.text

    check = response.json()["review_balance_check"]

    assert check["running_balance_status"] == "ok"
    assert check["running_balance_row_ids"] == []
    assert check["running_balance_structure_changed"] is False


def test_review_running_balances_after_amount_change(env, bank_pdfs):
    client, _, headers, _, _ = env

    response = upload(env, bank_pdfs["a_dare_avere.pdf"])
    assert response.status_code == 201, response.text

    draft = response.json()
    row = draft["rows"][1]
    url = f"{BASE}/{draft['id']}/rows/{row['id']}"

    response = client.patch(
        url,
        headers=headers,
        json={"version": 1, "amount": "2400.00"},
    )
    assert response.status_code == 200, response.text

    check = response.json()["review_balance_check"]

    assert check["running_balance_status"] == "mismatch"
    assert check["running_balance_row_ids"] == [row["id"]]
    assert check["running_balance_structure_changed"] is False

    response = client.patch(
        url,
        headers=headers,
        json={"version": 2, "amount": "2500.00"},
    )
    assert response.status_code == 200, response.text

    check = response.json()["review_balance_check"]

    assert check["running_balance_status"] == "ok"
    assert check["running_balance_row_ids"] == []


@pytest.mark.parametrize("operation", ["add", "delete", "change_date"])
def test_review_running_balances_after_structure_change(
    env, bank_pdfs, operation
):
    client, _, headers, _, _ = env

    response = upload(env, bank_pdfs["a_dare_avere.pdf"])
    assert response.status_code == 201, response.text

    draft = response.json()
    url = f"{BASE}/{draft['id']}"
    row_id = draft["rows"][1]["id"]

    if operation == "add":
        response = client.post(
            f"{url}/rows",
            headers=headers,
            json={
                "version": 1,
                "booking_date": "2026-01-21",
                "description": "Movimento manuale",
                "amount": "50.00",
            },
        )
        assert response.status_code == 201, response.text

    elif operation == "delete":
        response = client.post(
            f"{url}/rows/{row_id}/delete",
            headers=headers,
            json={"version": 1},
        )
        assert response.status_code == 200, response.text

    else:
        response = client.patch(
            f"{url}/rows/{row_id}",
            headers=headers,
            json={
                "version": 1,
                "booking_date": "2026-01-25",
            },
        )
        assert response.status_code == 200, response.text

    updated = response.json()
    check = updated["review_balance_check"]

    assert check["running_balance_status"] == "not_available"
    assert check["running_balance_structure_changed"] is True
    assert check["running_balance_row_ids"] == []

    assert check["status"] == (
        "ok" if operation == "change_date" else "mismatch"
    )

    assert updated["extraction_metadata"] == draft["extraction_metadata"]
    assert transaction_count(env) == 0


@pytest.mark.parametrize("override", [
    {},
    {"balance_override_acknowledged": True},
    {"balance_override_reason": "Importazione parziale"},
    {
        "balance_override_acknowledged": True,
        "balance_override_reason": "   ",
    },
])
def test_balance_mismatch_requires_explicit_override(
    env, bank_pdfs, override
):
    client, _, headers, _, _ = env

    response = upload(env, bank_pdfs["a_dare_avere.pdf"])
    assert response.status_code == 201, response.text

    draft = response.json()
    url = f"{BASE}/{draft['id']}"
    row_id = draft["rows"][1]["id"]

    response = client.patch(
        f"{url}/rows/{row_id}",
        headers=headers,
        json={"version": 1, "amount": "2400.00"},
    )
    assert response.status_code == 200, response.text

    response = client.post(
        f"{url}/confirm",
        headers=headers,
        json={
            "version": 2,
            "review_acknowledged": True,
            **override,
        },
    )

    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "balance_override_required"
    assert transaction_count(env) == 0

    response = client.get(url)
    assert response.status_code == 200
    assert response.json()["status"] == "pending"
    assert response.json()["version"] == 2


def test_balance_override_is_audited(env, bank_pdfs):
    client, factory, headers, _, _ = env

    response = upload(env, bank_pdfs["a_dare_avere.pdf"])
    assert response.status_code == 201, response.text

    draft = response.json()
    url = f"{BASE}/{draft['id']}"
    row_id = draft["rows"][1]["id"]

    response = client.patch(
        f"{url}/rows/{row_id}",
        headers=headers,
        json={"version": 1, "amount": "2400.00"},
    )
    assert response.status_code == 200, response.text

    payload = {
        "version": 2,
        "review_acknowledged": True,
        "balance_override_acknowledged": True,
        "balance_override_reason": "Importazione parziale verificata",
    }

    response = client.post(
        f"{url}/confirm",
        headers=headers,
        json=payload,
    )

    assert response.status_code == 200, response.text

    confirmed = response.json()
    assert confirmed["status"] == "confirmed"

    result = confirmed["confirmation_result"]
    override = result["balance_override"]

    assert override["acknowledged"] is True
    assert override["reason"] == payload["balance_override_reason"]
    assert set(override["anomalies"]) == {
        "status", "totals_status", "running_balance_status"
    }
    assert override["authorized_at"]
    assert result["review_balance_check"]["status"] == "mismatch"
    assert Decimal(result["review_balance_check"]["difference"]) == -100

    with factory() as db:
        saved = db.get(BankImportDraft, draft["id"])
        assert saved.confirmation_result == result
        assert override["authorized_by_user_id"] == saved.confirmed_by_user_id

    assert transaction_count(env) == 5

    response = client.post(
        f"{url}/confirm",
        headers=headers,
        json=payload,
    )
    assert response.status_code == 200
    assert response.json()["confirmation_result"] == result
    assert transaction_count(env) == 5


@pytest.mark.parametrize("with_override", [False, True])
def test_correct_balance_confirmation(env, bank_pdfs, with_override):
    client, _, headers, _, _ = env

    response = upload(env, bank_pdfs["a_dare_avere.pdf"])
    assert response.status_code == 201, response.text

    draft = response.json()

    payload = {
        "version": 1,
        "review_acknowledged": True,
    }

    if with_override:
        payload.update({
            "balance_override_acknowledged": True,
            "balance_override_reason": "Motivazione non necessaria",
        })

    response = client.post(
        f"{BASE}/{draft['id']}/confirm",
        headers=headers,
        json=payload,
    )

    if with_override:
        assert response.status_code == 422, response.text
        assert transaction_count(env) == 0
    else:
        assert response.status_code == 200, response.text
        result = response.json()["confirmation_result"]
        assert result["balance_override"] is None
        assert result["review_balance_check"]["status"] == "ok"
        assert transaction_count(env) == 5


def test_balance_override_cannot_bypass_incomplete_rows(env, bank_pdfs):
    client, _, headers, _, _ = env

    response = upload(env, bank_pdfs["a_dare_avere.pdf"])
    assert response.status_code == 201, response.text

    draft = response.json()
    url = f"{BASE}/{draft['id']}"
    row_id = draft["rows"][1]["id"]

    response = client.patch(
        f"{url}/rows/{row_id}",
        headers=headers,
        json={"version": 1, "amount": None},
    )
    assert response.status_code == 200, response.text

    response = client.post(
        f"{url}/confirm",
        headers=headers,
        json={
            "version": 2,
            "review_acknowledged": True,
            "balance_override_acknowledged": True,
            "balance_override_reason": "Autorizzazione straordinaria",
        },
    )

    assert response.status_code == 422, response.text
    assert transaction_count(env) == 0
    assert client.get(url).json()["status"] == "pending"


def test_balance_override_cannot_bypass_required_ocr(env, bank_pdfs):
    client, factory, headers, _, _ = env

    response = upload(env, bank_pdfs["a_dare_avere.pdf"])
    assert response.status_code == 201, response.text

    draft = response.json()
    url = f"{BASE}/{draft['id']}"

    with factory() as db:
        saved = db.get(BankImportDraft, draft["id"])
        saved.extraction_metadata = {
            **saved.extraction_metadata,
            "requires_ocr": True,
            "completeness": "requires_ocr",
            "ocr_pages": [1],
        }
        db.commit()

    response = client.post(
        f"{url}/confirm",
        headers=headers,
        json={
            "version": 1,
            "review_acknowledged": True,
            "balance_override_acknowledged": True,
            "balance_override_reason": "Autorizzazione straordinaria",
        },
    )

    assert response.status_code == 409, response.text
    assert transaction_count(env) == 0
    assert client.get(url).json()["status"] == "pending"


def test_confirmation_without_declared_balances(env, pdf_content):
    client, _, headers, _, _ = env

    response = upload(env, pdf_content)
    assert response.status_code == 201, response.text

    draft = response.json()

    assert draft["review_balance_check"]["status"] == "not_available"

    response = client.post(
        f"{BASE}/{draft['id']}/confirm",
        headers=headers,
        json={
            "version": 1,
            "review_acknowledged": True,
        },
    )

    assert response.status_code == 200, response.text

    result = response.json()["confirmation_result"]

    assert result["balance_override"] is None
    assert result["review_balance_check"]["status"] == "not_available"
    assert transaction_count(env) == 2


def test_incomplete_balance_hides_partial_calculations(env, bank_pdfs):
    client, _, headers, _, _ = env

    response = upload(env, bank_pdfs["a_dare_avere.pdf"])
    assert response.status_code == 201, response.text

    draft = response.json()
    assert draft["review_balance_check"]["calculation_complete"] is True

    url = f"{BASE}/{draft['id']}/rows/{draft['rows'][1]['id']}"

    response = client.patch(
        url,
        headers=headers,
        json={"version": 1, "amount": None},
    )
    assert response.status_code == 200, response.text

    check = response.json()["review_balance_check"]

    assert check["calculation_complete"] is False
    assert check["status"] == "not_available"
    assert check["totals_status"] == "not_available"

    for field in (
        "actual",
        "difference",
        "calculated_closing",
        "total_credits",
        "total_debits",
    ):
        assert check[field] is None

    response = client.patch(
        url,
        headers=headers,
        json={"version": 2, "amount": "2500.00"},
    )
    assert response.status_code == 200, response.text

    check = response.json()["review_balance_check"]

    assert check["calculation_complete"] is True
    assert check["status"] == "ok"
    assert Decimal(check["difference"]) == 0
    assert Decimal(check["calculated_closing"]) == Decimal("2434.94")
    assert transaction_count(env) == 0


@pytest.mark.parametrize("authorize_override", [False, True])
def test_original_running_balance_anomaly_requires_override(
    env, bank_pdfs, authorize_override
):
    client, factory, headers, _, _ = env

    response = upload(env, bank_pdfs["a_dare_avere.pdf"])
    assert response.status_code == 201, response.text

    draft = response.json()
    url = f"{BASE}/{draft['id']}"

    # Simula un'anomalia rilevata durante l'estrazione originale.
    with factory() as db:
        saved = db.get(BankImportDraft, draft["id"])
        metadata = dict(saved.extraction_metadata)
        metadata["balance_check"] = {
            **metadata["balance_check"],
            "running_balance_status": "mismatch",
        }
        saved.extraction_metadata = metadata
        db.commit()

    response = client.patch(
        f"{url}/rows/{draft['rows'][1]['id']}",
        headers=headers,
        json={
            "version": 1,
            "booking_date": "2026-01-25",
        },
    )
    assert response.status_code == 200, response.text

    check = response.json()["review_balance_check"]

    assert check["status"] == "ok"
    assert check["totals_status"] == "ok"
    assert check["running_balance_status"] == "not_available"
    assert check["original_running_balance_status"] == "mismatch"
    assert check["unresolved_original_running_balance"] is True

    payload = {
        "version": 2,
        "review_acknowledged": True,
    }

    if authorize_override:
        payload.update({
            "balance_override_acknowledged": True,
            "balance_override_reason": "Movimenti verificati manualmente",
        })

    response = client.post(
        f"{url}/confirm",
        headers=headers,
        json=payload,
    )

    if authorize_override:
        assert response.status_code == 200, response.text

        result = response.json()["confirmation_result"]

        assert result["balance_override"]["anomalies"] == [
            "unresolved_original_running_balance"
        ]
        assert transaction_count(env) == 5
    else:
        assert response.status_code == 422, response.text

        detail = response.json()["detail"]
        assert detail["code"] == "balance_override_required"
        assert "unresolved_original_running_balance" in detail["anomalies"]
        assert transaction_count(env) == 0
        assert client.get(url).json()["status"] == "pending"


@pytest.mark.parametrize("status", ["pending", "confirmed", "discarded"])
def test_generic_endpoints_cannot_bypass_bank_review(
    env, pdf_content, status
):
    client, factory, headers, _, directory = env

    draft = create_draft(env, pdf_content)
    draft_url = f"{BASE}/{draft['id']}"
    document_id = draft["document"]["id"]

    if status == "confirmed":
        response = client.post(
            f"{draft_url}/confirm",
            headers=headers,
            json={"version": 1, "review_acknowledged": True},
        )
        assert response.status_code == 200, response.text

    elif status == "discarded":
        response = client.post(
            f"{draft_url}/discard",
            headers=headers,
            json={"version": 1, "reason": "Documento scartato"},
        )
        assert response.status_code == 200, response.text

    expected_count = 2 if status == "confirmed" else 0

    csv_content = (
        b"date,description,amount\n"
        b"2026-07-12,Movimento aggiuntivo,300.00\n"
    )

    response = client.post(
        "/imports/bank-csv",
        headers=headers,
        files={"file": ("bypass.csv", csv_content, "text/csv")},
        data={"document_id": str(document_id)},
    )
    assert response.status_code == 409, response.text

    assert transaction_count(env) == expected_count
    assert client.get(draft_url).json()["status"] == status

    with factory() as db:
        document = db.get(Document, document_id)
        assert document is not None
        assert (directory / document.stored_filename).read_bytes() == pdf_content


    with factory() as db:
        before = [
            (t.id, t.date, t.description, t.amount)
            for t in db.scalars(
                select(Transaction)
                .where(Transaction.document_id == document_id)
                .order_by(Transaction.id)
            ).all()
        ]

    assert len(before) == expected_count

    response = client.delete(
        f"/documents/{document_id}",
        headers=headers,
    )
    assert response.status_code == 200, response.text

    assert client.get(draft_url).status_code == 404
    assert transaction_count(env) == expected_count

    with factory() as db:
        document = db.get(Document, document_id)
        saved_draft = db.get(BankImportDraft, draft["id"])

        assert document is not None
        assert document.deleted_at is not None
        assert document.deleted_by_user_id is not None
        assert saved_draft is not None
        assert saved_draft.status == status
        assert len(saved_draft.rows) == len(draft["rows"])

        assert (directory / document.stored_filename).read_bytes() == pdf_content

        for saved_row, original_row in zip(saved_draft.rows, draft["rows"]):
            assert saved_row.original_values == original_row["original_values"]
            assert saved_row.flags == original_row["flags"]

        for transaction_id, date, description, amount in before:
            transaction = db.get(Transaction, transaction_id)
            assert transaction is not None
            assert transaction.document_id == document_id
            assert transaction.date == date
            assert transaction.description == description
            assert transaction.amount == amount

    history = client.get("/documents")
    assert history.status_code == 200, history.text
    assert all(item["id"] != document_id for item in history.json())

    drafts = client.get(BASE, params={"status": "all"})
    assert drafts.status_code == 200, drafts.text
    assert all(item["id"] != draft["id"] for item in drafts.json()["items"])

    response = client.delete(
        f"/documents/{document_id}",
        headers=headers,
    )
    assert response.status_code == 404

    response = client.post(
        f"{draft_url}/confirm",
        headers=headers,
        json={"version": 1, "review_acknowledged": True},
    )
    assert response.status_code == 404

    response = client.post(
        BASE,
        headers=headers,
        files={"file": ("ricaricato.pdf", pdf_content, "application/pdf")},
        data={"month": "2026-07", "auto_import": "true"},
    )
    assert response.status_code == 201, response.text

    uploaded = response.json()

    assert uploaded["id"] != draft["id"]
    assert uploaded["document"]["id"] != document_id
    assert "restored_document" not in uploaded

    assert uploaded["status"] == "confirmed"
    assert transaction_count(env) == 2

    if status == "confirmed":
        result = uploaded["confirmation_result"]
        assert result["previously_confirmed"] is True
        assert result["imported_rows"] == 0
        assert result["skipped_rows"] == 2
        assert "previous_confirmation_draft_id" not in result

    with factory() as db:
        document = db.get(Document, document_id)
        old_draft = db.get(BankImportDraft, draft["id"])
        new_draft = db.get(BankImportDraft, uploaded["id"])

        assert document.deleted_at is not None
        assert document.deleted_by_user_id is not None
        assert old_draft.document_deleted_at == document.deleted_at
        assert old_draft.status == status
        assert new_draft.document_deleted_at is None
        assert new_draft.source_sha256 == old_draft.source_sha256

    assert client.get(draft_url).status_code == 404

    history = client.get("/documents")
    assert history.status_code == 200
    ids = {item["id"] for item in history.json()}
    assert document_id not in ids
    assert uploaded["document"]["id"] in ids

    duplicate = upload(env, pdf_content)
    assert duplicate.status_code == 409, duplicate.text


@pytest.fixture
def protected_env(env, monkeypatch):
    from app.routers import upload_files

    client, _, _, _, directory = env

    client.app.include_router(upload_files.router)

    monkeypatch.setattr(
        upload_files.config,
        "UPLOAD_DOCUMENTS_DIR",
        str(directory),
    )

    return env


def test_original_pdf_protected_download(protected_env, pdf_content):
    client, _, _, _, _ = protected_env

    draft = create_draft(protected_env, pdf_content)
    url = draft["document"]["file_url"]

    response = client.get(url)

    assert response.status_code == 200, response.text
    assert response.content == pdf_content
    assert response.headers["content-type"] == "application/pdf"
    assert "no-store" in response.headers["cache-control"]
    assert response.headers["x-content-type-options"] == "nosniff"


def test_original_pdf_anonymous_download_denied(
    protected_env, pdf_content
):
    client, _, _, _, _ = protected_env

    draft = create_draft(protected_env, pdf_content)
    url = draft["document"]["file_url"]

    client.cookies.clear()
    client.headers.pop("X-Expected-Bar-ID", None)
    client.headers.pop("X-Expected-Session-ID", None)

    response = client.get(url)

    assert response.status_code == 401, response.text


@pytest.mark.parametrize("scope, expected", [
    ("documents.view_own", 404),
    ("documents.view_all", 200),
])
def test_original_pdf_staff_read_scope(
    protected_env, pdf_content, scope, expected
):
    client, _, _, _, _ = protected_env

    draft = create_draft(protected_env, pdf_content)
    url = draft["document"]["file_url"]

    create_staff(protected_env, [scope])
    staff_login(protected_env)

    response = client.get(url)
    assert response.status_code == expected, response.text

    if expected == 200:
        assert response.content == pdf_content


def test_bank_permissions_revoked_during_active_session(
    protected_env, pdf_content
):
    from app.models.membership_permission import MembershipPermission

    client, factory, _, _, _ = protected_env

    draft = create_draft(protected_env, pdf_content)
    url = f"{BASE}/{draft['id']}"
    file_url = draft["document"]["file_url"]

    create_staff(protected_env, [
        "documents.view_all",
        "documents.edit",
        "documents.review",
    ])

    staff_env = staff_login(protected_env)
    headers = staff_env[2]

    assert client.get(url).status_code == 200
    assert client.get(file_url).status_code == 200

    with factory() as db:
        permissions = db.scalars(
            select(MembershipPermission).where(
                MembershipPermission.permission.in_([
                    "documents.edit",
                    "documents.review",
                ])
            )
        ).all()

        assert len(permissions) == 2

        for permission in permissions:
            db.delete(permission)

        db.commit()

    response = client.patch(
        f"{url}/rows/{draft['rows'][0]['id']}",
        headers=headers,
        json={"version": 1, "amount": "-120.00"},
    )
    assert response.status_code == 403, response.text

    response = client.post(
        f"{url}/confirm",
        headers=headers,
        json={"version": 1, "review_acknowledged": True},
    )
    assert response.status_code == 403, response.text

    response = client.post(
        f"{url}/discard",
        headers=headers,
        json={"version": 1, "reason": "Scarto"},
    )
    assert response.status_code == 403, response.text

    assert client.get(url).status_code == 200
    assert client.get(file_url).status_code == 200

    with factory() as db:
        permission = db.scalar(
            select(MembershipPermission).where(
                MembershipPermission.permission == "documents.view_all"
            )
        )

        assert permission is not None
        db.delete(permission)
        db.commit()

    assert client.get(url).status_code == 403
    assert client.get(file_url).status_code == 403
    assert transaction_count(protected_env) == 0

    with factory() as db:
        saved = db.get(BankImportDraft, draft["id"])
        assert saved.status == "pending"
        assert saved.version == 1


def test_confirmation_rollback_is_atomic(env, pdf_content, monkeypatch):
    client, factory, headers, _, _ = env

    draft = create_draft(env, pdf_content)
    url = f"{BASE}/{draft['id']}"

    original_import = bank_imports.import_bank_transactions

    def failing_import(rows, db, *args, **kwargs):
        original_import(rows, db, *args, **kwargs)
        db.flush()
        raise RuntimeError("Simulated import failure")

    with monkeypatch.context() as patch:
        patch.setattr(
            bank_imports,
            "import_bank_transactions",
            failing_import,
        )

        with pytest.raises(RuntimeError, match="Simulated import failure"):
            client.post(
                f"{url}/confirm",
                headers=headers,
                json={
                    "version": 1,
                    "review_acknowledged": True,
                },
            )

    assert transaction_count(env) == 0

    with factory() as db:
        saved = db.get(BankImportDraft, draft["id"])
        assert saved.status == "pending"
        assert saved.version == 1
        assert saved.confirmation_result is None
        assert saved.confirmed_at is None
        assert saved.document.status == "Da verificare"

    # Dopo il rollback, la conferma deve funzionare normalmente.
    response = client.post(
        f"{url}/confirm",
        headers=headers,
        json={
            "version": 1,
            "review_acknowledged": True,
        },
    )

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "confirmed"
    assert transaction_count(env) == 2


def test_upload_rollback_removes_original_file(
    env, pdf_content, monkeypatch
):
    client, factory, _, _, directory = env

    with factory() as db:
        initial_documents = db.scalar(
            select(func.count(Document.id))
        )
        initial_drafts = db.scalar(
            select(func.count(BankImportDraft.id))
        )

    initial_files = set(directory.iterdir())

    def failing_response(*args, **kwargs):
        raise RuntimeError("Simulated draft persistence failure")

    with monkeypatch.context() as patch:
        patch.setattr(
            bank_imports,
            "draft_to_dict",
            failing_response,
        )

        with pytest.raises(
            RuntimeError,
            match="Simulated draft persistence failure",
        ):
            upload(env, pdf_content)

    with factory() as db:
        assert db.scalar(
            select(func.count(Document.id))
        ) == initial_documents

        assert db.scalar(
            select(func.count(BankImportDraft.id))
        ) == initial_drafts

    assert set(directory.iterdir()) == initial_files
    assert transaction_count(env) == 0

    # Lo stesso PDF deve poter essere caricato nuovamente.
    draft = create_draft(env, pdf_content)
    assert draft["status"] == "pending"
    assert transaction_count(env) == 0


def upload_automatic(env, content, filename="automatic.pdf"):
    client, _, headers, _, _ = env

    return client.post(
        BASE,
        headers=headers,
        files={"file": (filename, content, "application/pdf")},
        data={"month": "2026-07", "auto_import": "true"},
    )



def test_automatic_import_with_balances(env, bank_pdfs):
    response = upload_automatic(env, bank_pdfs["a_dare_avere.pdf"])
    assert response.status_code == 201, response.text

    draft = response.json()
    assert draft["status"] == "confirmed", draft
    assert draft["confirmation_result"]["automatic_import"] is True
    assert draft["confirmation_result"]["review_acknowledged"] is False
    assert transaction_count(env) == 5



def test_automatic_import_without_balances(env, pdf_content):
    response = upload_automatic(env, pdf_content)
    assert response.status_code == 201, response.text

    draft = response.json()
    assert draft["status"] == "confirmed", draft
    assert draft["review_balance_check"]["status"] == "not_available"
    assert transaction_count(env) == 2



def test_automatic_import_rejects_identical_document(env, pdf_content):
    response = upload_automatic(env, pdf_content)
    assert response.status_code == 201, response.text
    assert response.json()["status"] == "confirmed"

    response = upload_automatic(env, pdf_content, "renamed.pdf")
    assert response.status_code == 409, response.text
    assert transaction_count(env) == 2



def test_automatic_import_keeps_anomalous_draft(
    env, pdf_content, monkeypatch
):
    original_parse = bank_imports.parse_statement

    def parse_with_anomaly(*args, **kwargs):
        result = original_parse(*args, **kwargs)
        result.completeness = "partial"
        return result

    monkeypatch.setattr(
        bank_imports, "parse_statement", parse_with_anomaly
    )

    response = upload_automatic(env, pdf_content)
    assert response.status_code == 201, response.text
    assert response.json()["status"] == "pending"
    assert transaction_count(env) == 0



@pytest.mark.parametrize(
    "permissions,expected_status,expected_count",
    [
        ([], 403, 0),
        (["documents.view_all"], 403, 0),
        (["documents.upload"], 403, 0),
        (
            ["documents.view_all", "documents.upload"],
            201, 2,
        ),
        (
            ["documents.view_own", "documents.upload"],
            201, 2,
        ),
    ],
)
def test_automatic_import_permissions(
    env, pdf_content, permissions, expected_status, expected_count
):
    create_staff(env, permissions)
    staff = staff_login(env)

    response = upload_automatic(staff, pdf_content)
    assert response.status_code == expected_status, response.text

    if expected_status == 201:
        assert response.json()["status"] == "confirmed"

    assert transaction_count(env) == expected_count



@pytest.fixture
def signed_amount_pdf(tmp_path):
    def generate(first_amount="20,00"):
        page = build_page(
            {
                "date": Col(40),
                "desc": Col(130),
                "amount": Col(520, "right"),
            },
            [{
                "date": "Data contabile",
                "desc": "Descrizione",
                "amount": "Importo",
            }],
            [
                {
                    "date": "2026-07-10",
                    "desc": "Pagamento Torrefazione Torino",
                    "amount": first_amount,
                },
                {
                    "date": "2026-07-11",
                    "desc": "Incasso POS",
                    "amount": "150,00",
                },
            ],
        )

        return generate_pdfs(
            {"signed.pdf": [page]},
            tmp_path / "signed-pdf-fixtures",
        )["signed.pdf"]

    return generate



def unresolved_sign(row):
    return any(
        flag.get("code") == "segno_non_verificabile"
        and not flag.get("resolved")
        for flag in row["flags"]
    )



@pytest.mark.parametrize("confirmed_amount", ["20.00", "-20.00"])
def test_explicit_sign_confirmation(
    env, signed_amount_pdf, confirmed_amount
):
    client, _, headers, _, _ = env

    response = upload_automatic(env, signed_amount_pdf())
    assert response.status_code == 201, response.text

    draft = response.json()
    assert draft["status"] == "pending"
    assert transaction_count(env) == 0
    assert all(unresolved_sign(row) for row in draft["rows"])

    url = f"{BASE}/{draft['id']}"
    original = draft["rows"][0]
    row_url = f"{url}/rows/{original['id']}"

    # Riproduce il salvataggio dalla matita.
    response = client.patch(
        row_url,
        headers=headers,
        json={
            "version": draft["version"],
            "booking_date": original["booking_date"],
            "value_date": original["value_date"],
            "description": "Descrizione corretta",
            "amount": original["amount"],
        },
    )
    assert response.status_code == 200, response.text

    draft = response.json()
    assert unresolved_sign(draft["rows"][0])
    assert draft["rows"][0]["description"] == "Descrizione corretta"

    # Anche cambiare il valore non conferma il segno.
    for amount in ["25.00", "20.00"]:
        response = client.patch(
            row_url,
            headers=headers,
            json={"version": draft["version"], "amount": amount},
        )
        assert response.status_code == 200, response.text
        draft = response.json()
        assert unresolved_sign(draft["rows"][0])

    # L'importazione deve rimanere bloccata.
    response = client.post(
        f"{url}/confirm",
        headers=headers,
        json={
            "version": draft["version"],
            "review_acknowledged": True,
        },
    )
    assert response.status_code == 422, response.text
    assert transaction_count(env) == 0

    # Conferma esplicita, anche senza variazione del valore.
    response = client.patch(
        row_url,
        headers=headers,
        json={
            "version": draft["version"],
            "amount": confirmed_amount,
            "confirm_sign": True,
        },
    )
    assert response.status_code == 200, response.text

    draft = response.json()
    assert not unresolved_sign(draft["rows"][0])
    assert unresolved_sign(draft["rows"][1])
    assert Decimal(draft["rows"][0]["amount"]) == Decimal(
        confirmed_amount
    )
    assert draft["rows"][0]["original_values"] == original["original_values"]

    # Conferma anche il secondo movimento.
    response = client.patch(
        f"{url}/rows/{draft['rows'][1]['id']}",
        headers=headers,
        json={
            "version": draft["version"],
            "amount": "150.00",
            "confirm_sign": True,
        },
    )
    assert response.status_code == 200, response.text

    draft = response.json()
    assert not any(unresolved_sign(row) for row in draft["rows"])

    response = client.post(
        f"{url}/confirm",
        headers=headers,
        json={
            "version": draft["version"],
            "review_acknowledged": True,
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "confirmed"
    assert transaction_count(env) == 2



@pytest.mark.parametrize("payload", [
    {"confirm_sign": True},
    {"confirm_sign": True, "description": "Modifica"},
    {"confirm_sign": True, "amount": None},
    {"confirm_sign": "true", "amount": "20.00"},
])
def test_invalid_sign_confirmation(
    env, signed_amount_pdf, payload
):
    client, _, headers, _, _ = env
    draft = create_draft(env, signed_amount_pdf())
    url = f"{BASE}/{draft['id']}"

    response = client.patch(
        f"{url}/rows/{draft['rows'][0]['id']}",
        headers=headers,
        json={"version": draft["version"], **payload},
    )
    assert response.status_code == 422, response.text

    current = client.get(url).json()
    assert current["version"] == draft["version"]
    assert unresolved_sign(current["rows"][0])
    assert transaction_count(env) == 0



def test_null_amount_reopens_sign_review(env, signed_amount_pdf):
    client, _, headers, _, _ = env
    draft = create_draft(env, signed_amount_pdf())
    url = f"{BASE}/{draft['id']}/rows/{draft['rows'][0]['id']}"

    response = client.patch(
        url,
        headers=headers,
        json={
            "version": draft["version"],
            "amount": "20.00",
            "confirm_sign": True,
        },
    )
    assert response.status_code == 200, response.text
    draft = response.json()
    assert not unresolved_sign(draft["rows"][0])

    response = client.patch(
        url,
        headers=headers,
        json={"version": draft["version"], "amount": None},
    )
    assert response.status_code == 200, response.text
    assert unresolved_sign(response.json()["rows"][0])



def test_automatic_import_signed_column(env, signed_amount_pdf):
    response = upload_automatic(
        env, signed_amount_pdf("-20,00")
    )
    assert response.status_code == 201, response.text

    draft = response.json()
    assert draft["status"] == "confirmed", draft
    assert draft["confirmation_result"]["automatic_import"] is True
    assert not any(unresolved_sign(row) for row in draft["rows"])
    assert Decimal(draft["rows"][0]["amount"]) == Decimal("-20.00")
    assert Decimal(draft["rows"][1]["amount"]) == Decimal("150.00")
    assert transaction_count(env) == 2


@pytest.mark.parametrize(
    "existing_indices,expected_imported",
    [
        ([], 2),
        ([0], 1),
        ([1], 1),
        ([0, 1], 0),
    ],
)
def test_bank_pdf_history_period_with_duplicates(
    env, pdf_content, existing_indices, expected_imported
):
    client, _, headers, _, _ = env
    draft = create_draft(env, pdf_content)
    url = f"{BASE}/{draft['id']}"
    document_id = draft["document"]["id"]

    for index in existing_indices:
        seed_existing_transaction(env, draft["rows"][index])

    response = client.get(url)
    assert response.status_code == 200, response.text

    response = client.post(
        f"{url}/confirm",
        headers=headers,
        json={
            "version": draft["version"],
            "review_acknowledged": True,
            "duplicate_candidates_seen": response.json()["duplicate_candidates"],
            "force_import_row_ids": [],
        },
    )

    assert response.status_code == 200, response.text
    result = response.json()["confirmation_result"]

    assert result["imported_rows"] == expected_imported
    assert result["skipped_rows"] == len(existing_indices)
    assert transaction_count(env) == 2

    response = client.get(
        "/documents", params={"month": "2026-07"}
    )
    assert response.status_code == 200, response.text

    document = next(
        d for d in response.json() if d["id"] == document_id
    )

    assert document["effective_date"] == "2026-07-10"
    assert document["effective_date_end"] == "2026-07-11"
    assert document["bank_import_status"] == "confirmed"



def test_bank_pdf_history_period_pending(env, pdf_content):
    client, _, _, _, _ = env
    draft = create_draft(env, pdf_content)

    assert transaction_count(env) == 0

    response = client.get(
        "/documents", params={"month": "2026-07"}
    )
    assert response.status_code == 200, response.text

    document = next(
        d for d in response.json()
        if d["id"] == draft["document"]["id"]
    )

    assert document["effective_date"] == "2026-07-10"
    assert document["effective_date_end"] == "2026-07-11"
    assert document["bank_import_status"] == "pending"



@pytest.mark.parametrize("include_new", [False, True])
def test_automatic_import_overlapping_pdf(
    env, pdf_content, tmp_path, include_new
):
    response = upload_automatic(env, pdf_content)
    assert response.status_code == 201, response.text
    assert response.json()["status"] == "confirmed"

    rows = [
        {
            "date": "10/07/2026",
            "desc": "Bonifico Fornitore",
            "amount": "-100,00",
        },
        {
            "date": "11/07/2026",
            "desc": "Incasso POS",
            "amount": "250,00",
        },
    ]

    if include_new:
        rows.append({
            "date": "12/07/2026",
            "desc": "Nuovo incasso POS",
            "amount": "300,00",
        })

    page = build_page(
        {
            "date": Col(40),
            "desc": Col(130),
            "amount": Col(520, "right"),
        },
        [{
            "date": "Data contabile",
            "desc": "Descrizione",
            "amount": "Importo",
        }],
        rows,
    )

    content = generate_pdfs(
        {"updated.pdf": [page]},
        tmp_path / "overlapping-pdf",
    )["updated.pdf"]

    assert content != pdf_content

    response = upload_automatic(env, content, "updated.pdf")
    assert response.status_code == 201, response.text

    draft = response.json()
    assert draft["status"] == "confirmed", draft

    result = draft["confirmation_result"]
    assert result["automatic_import"] is True
    assert result["imported_rows"] == int(include_new)
    assert result["skipped_rows"] == 2
    assert transaction_count(env) == 2 + int(include_new)

    client, _, _, _, _ = env
    response = client.get(
        "/documents", params={"month": "2026-07"}
    )
    assert response.status_code == 200, response.text

    document = next(
        d for d in response.json()
        if d["id"] == draft["document"]["id"]
    )

    assert document["effective_date"] == "2026-07-10"
    assert document["effective_date_end"] == (
        "2026-07-12" if include_new else "2026-07-11"
    )



def test_bank_pdf_history_actual_month(env, signed_amount_pdf):
    client, _, headers, _, _ = env

    response = client.post(
        BASE,
        headers=headers,
        files={
            "file": (
                "estratto_conto_luglio.pdf",
                signed_amount_pdf(),
                "application/pdf",
            )
        },
        data={"month": "2026-12", "auto_import": "true"},
    )

    assert response.status_code == 201, response.text
    draft = response.json()
    assert draft["status"] == "pending"

    document_id = draft["document"]["id"]

    def visible(month):
        response = client.get(
            "/documents", params={"month": month}
        )
        assert response.status_code == 200, response.text
        return any(
            d["id"] == document_id for d in response.json()
        )

    def update_date(draft, index, date):
        response = client.patch(
            f"{BASE}/{draft['id']}/rows/{draft['rows'][index]['id']}",
            headers=headers,
            json={
                "version": draft["version"],
                "booking_date": date,
            },
        )
        assert response.status_code == 200, response.text
        return response.json()

    # Il mese di caricamento non prevale sulle date contabili.
    assert visible("2026-07")
    assert not visible("2026-12")
    assert not visible("2026-08")

    # Estratto conto plurimensile, senza mesi intermedi fittizi.
    draft = update_date(draft, 1, "2026-09-11")

    assert visible("2026-07")
    assert visible("2026-09")
    assert not visible("2026-08")
    assert not visible("2026-12")

    # Eliminare una data deve aggiornare il filtro.
    draft = update_date(draft, 0, None)

    assert not visible("2026-07")
    assert visible("2026-09")

    # Eliminare una riga deve escluderne la data.
    response = client.post(
        f"{BASE}/{draft['id']}/rows/{draft['rows'][1]['id']}/delete",
        headers=headers,
        json={"version": draft["version"]},
    )

    assert response.status_code == 200, response.text

    # Senza date attive si torna al mese di caricamento.
    assert not visible("2026-07")
    assert not visible("2026-09")
    assert visible("2026-12")
    assert transaction_count(env) == 0



@pytest.mark.parametrize("auto_import", [False, True])
def test_bank_pdf_history_confirmed_actual_month(
    env, pdf_content, auto_import
):
    client, _, headers, _, _ = env

    response = client.post(
        BASE,
        headers=headers,
        files={
            "file": ("estratto.pdf", pdf_content, "application/pdf")
        },
        data={
            "month": "2026-12",
            "auto_import": str(auto_import).lower(),
        },
    )

    assert response.status_code == 201, response.text
    draft = response.json()

    if not auto_import:
        response = client.post(
            f"{BASE}/{draft['id']}/confirm",
            headers=headers,
            json={
                "version": draft["version"],
                "review_acknowledged": True,
            },
        )
        assert response.status_code == 200, response.text
        draft = response.json()

    assert draft["status"] == "confirmed"
    document_id = draft["document"]["id"]

    for month, expected in [
        ("2026-07", True),
        ("2026-12", False),
        ("2026-08", False),
    ]:
        response = client.get(
            "/documents", params={"month": month}
        )
        assert response.status_code == 200, response.text

        visible = any(
            d["id"] == document_id for d in response.json()
        )
        assert visible == expected

    assert transaction_count(env) == 2


@pytest.mark.parametrize("confirmed", [False, True])
def test_deleted_bank_pdf_protected_access(
    protected_env, pdf_content, confirmed
):
    client, factory, headers, _, directory = protected_env
    draft = create_draft(protected_env, pdf_content)
    document_id = draft["document"]["id"]
    url = draft["document"]["file_url"]

    if confirmed:
        response = client.post(
            f"{BASE}/{draft['id']}/confirm",
            headers=headers,
            json={"version": 1, "review_acknowledged": True},
        )
        assert response.status_code == 200, response.text

    original = client.get(url)
    assert original.status_code == 200
    assert original.content == pdf_content

    response = client.delete(
        f"/documents/{document_id}", headers=headers
    )
    assert response.status_code == 200, response.text
    assert client.get(url).status_code == 404

    response = client.post(
        "/imports/bank-csv",
        headers=headers,
        files={
            "file": (
                "bypass.csv",
                b"date,description,amount\n2026-07-12,Extra,100.00\n",
                "text/csv",
            )
        },
        data={"document_id": str(document_id)},
    )
    assert response.status_code == 404, response.text
    assert transaction_count(protected_env) == (2 if confirmed else 0)

    with factory() as db:
        document = db.get(Document, document_id)
        assert document.deleted_at is not None
        assert (directory / document.stored_filename).read_bytes() == pdf_content

    response = client.post(
        BASE,
        headers=headers,
        files={"file": ("restore.pdf", pdf_content, "application/pdf")},
        data={"month": "2026-07", "auto_import": "true"},
    )
    assert response.status_code == 201, response.text
    uploaded = response.json()

    assert uploaded["id"] != draft["id"]
    assert uploaded["document"]["id"] != document_id
    assert client.get(url).status_code == 404

    downloaded = client.get(uploaded["document"]["file_url"])
    assert downloaded.status_code == 200
    assert downloaded.content == pdf_content

    assert uploaded["status"] == "confirmed"

    if confirmed:
        assert uploaded["confirmation_result"]["previously_confirmed"]
        assert uploaded["confirmation_result"]["imported_rows"] == 0
    assert transaction_count(protected_env) == 2

    with factory() as db:
        document = db.get(Document, document_id)
        assert document.deleted_at is not None
        assert document.deleted_by_user_id is not None
        assert (directory / document.stored_filename).read_bytes() == pdf_content


def test_deleted_bank_csv_preserves_transactions(
    protected_env, monkeypatch
):
    from app.routers import documents

    client, factory, headers, bar_id, directory = protected_env

    previews = directory / "previews"
    previews.mkdir(exist_ok=True)

    monkeypatch.setattr(
        documents, "UPLOAD_DOCUMENTS_DIR", str(directory)
    )
    monkeypatch.setattr(
        documents, "UPLOAD_PREVIEWS_DIR", str(previews)
    )
    monkeypatch.setattr(
        documents, "get_document_path",
        lambda filename: str(directory / filename),
    )
    monkeypatch.setattr(
        documents, "get_preview_path",
        lambda filename: str(previews / filename),
    )
    monkeypatch.setattr(
        documents, "ensure_upload_dirs", lambda: None
    )

    content = (
        b"date,description,amount\n"
        b"2026-07-12,Pagamento fornitore,-100.00\n"
        b"2026-07-13,Incasso POS,250.00\n"
    )

    def upload_csv():
        return client.post(
            "/imports/bank-csv",
            headers=headers,
            files={"file": ("bank.csv", content, "text/csv")},
            data={"month": "2026-07"},
        )

    response = upload_csv()
    assert response.status_code == 200, response.text
    assert response.json()["imported_rows"] == 2

    with factory() as db:
        document = db.scalar(
            select(Document).where(
                Document.bar_id == bar_id,
                Document.section == "bank",
            )
        )
        document_id = document.id
        url = document.file_url

        before = [
            (t.id, t.date, t.description, t.amount, t.document_id)
            for t in db.scalars(
                select(Transaction).where(
                    Transaction.document_id == document_id
                ).order_by(Transaction.id)
            ).all()
        ]

    original = client.get(url)
    assert original.status_code == 200, original.text
    assert original.content == content

    response = client.delete(
        f"/documents/{document_id}", headers=headers
    )
    assert response.status_code == 200, response.text
    assert client.get(url).status_code == 404

    history = client.get("/documents")
    assert history.status_code == 200
    assert all(d["id"] != document_id for d in history.json())

    with factory() as db:
        document = db.get(Document, document_id)
        assert document.deleted_at is not None
        assert document.deleted_by_user_id is not None
        assert (directory / document.stored_filename).read_bytes() == content

        after = [
            (t.id, t.date, t.description, t.amount, t.document_id)
            for t in db.scalars(
                select(Transaction).where(
                    Transaction.document_id == document_id
                ).order_by(Transaction.id)
            ).all()
        ]
        assert after == before

    response = client.post(
        "/imports/bank-csv",
        headers=headers,
        files={"file": ("bank.csv", content, "text/csv")},
        data={"document_id": str(document_id)},
    )
    assert response.status_code == 404, response.text

    response = upload_csv()
    assert response.status_code == 200, response.text
    assert response.json()["imported_rows"] == 0
    assert response.json()["skipped_rows"] == 2
    assert transaction_count(protected_env) == 2


@pytest.mark.parametrize(
    "permissions,delete_status",
    [
        (["documents.view_all"], 403),
        (["documents.delete"], 403),
        (["documents.view_own", "documents.delete"], 404),
        (["documents.view_all", "documents.delete"], 200),
    ],
)
def test_bank_soft_delete_staff_permissions(
    env, pdf_content, permissions, delete_status
):
    draft = create_draft(env, pdf_content)
    document_id = draft["document"]["id"]

    create_staff(env, permissions)
    staff = staff_login(env)
    client, factory, headers, _, _ = staff

    response = client.delete(
        f"/documents/{document_id}", headers=headers
    )
    assert response.status_code == delete_status, response.text

    with factory() as db:
        document = db.get(Document, document_id)
        assert document is not None
        assert (document.deleted_at is not None) == (
            delete_status == 200
        )


@pytest.mark.parametrize(
    "permissions,upload_status",
    [
        (["documents.view_all"], 403),
        (["documents.upload"], 403),
        (["documents.view_own", "documents.upload"], 201),
        (["documents.view_all", "documents.upload"], 201),
    ],
)
def test_bank_reupload_staff_permissions(
    env, pdf_content, permissions, upload_status
):
    client, factory, headers, _, _ = env
    draft = create_draft(env, pdf_content)
    document_id = draft["document"]["id"]

    response = client.delete(
        f"/documents/{document_id}", headers=headers
    )
    assert response.status_code == 200, response.text

    create_staff(env, permissions)
    staff = staff_login(env)

    response = upload(staff, pdf_content)
    assert response.status_code == upload_status, response.text

    with factory() as db:
        document = db.get(Document, document_id)
        assert document is not None
        assert document.deleted_at is not None
        assert document.deleted_by_user_id is not None

    if upload_status == 201:
        uploaded = response.json()
        assert uploaded["id"] != draft["id"]
        assert uploaded["document"]["id"] != document_id
        assert "restored_document" not in uploaded

    assert staff[0].get(
        f"{BASE}/{draft['id']}"
    ).status_code in (403, 404)

    assert transaction_count(env) == 0


def test_bank_soft_delete_preserves_payment(env, pdf_content):
    from app.models.payment import Payment, PaymentMethod
    from app.models.invoice import Invoice, InvoiceStatus
    from app.models.invoice_payment_link import InvoicePaymentLink

    client, factory, headers, bar_id, _ = env

    draft = create_draft(env, pdf_content)
    document_id = draft["document"]["id"]

    response = client.post(
        f"{BASE}/{draft['id']}/confirm",
        headers=headers,
        json={"version": 1, "review_acknowledged": True},
    )
    assert response.status_code == 200, response.text

    with factory() as db:
        transaction = db.scalar(
            select(Transaction).where(
                Transaction.document_id == document_id,
                Transaction.amount < 0,
            ).order_by(Transaction.id)
        )
        assert transaction is not None

        transaction_id = transaction.id

        payment = Payment(
            bar_id=bar_id,
            date=transaction.date,
            amount=abs(transaction.amount),
            method=PaymentMethod.bank_transfer,
            counterparty=transaction.counterparty,
            reference="Pagamento di test",
            transaction_id=transaction_id,
        )

        db.add(payment)
        db.flush()
        payment_id = payment.id

        invoice = Invoice(
            bar_id=bar_id,
            supplier=transaction.counterparty,
            invoice_number="SOFT-DELETE-TEST",
            issue_date=transaction.date,
            due_date=transaction.date,
            total=payment.amount,
            vat=0,
            status=InvoiceStatus.paid,
        )
        db.add(invoice)
        db.flush()
        invoice_id = invoice.id

        link = InvoicePaymentLink(
            bar_id=bar_id,
            invoice_id=invoice_id,
            payment_id=payment_id,
        )
        db.add(link)
        db.flush()
        link_id = link.id

        before = (
            payment.date,
            payment.amount,
            payment.counterparty,
            payment.reference,
            payment.transaction_id,
        )
        db.commit()

    response = client.delete(
        f"/documents/{document_id}", headers=headers
    )
    assert response.status_code == 200, response.text

    with factory() as db:
        payment = db.get(Payment, payment_id)
        transaction = db.get(Transaction, transaction_id)

        assert payment is not None
        assert transaction is not None
        assert transaction.document_id == document_id

        assert (
            payment.date,
            payment.amount,
            payment.counterparty,
            payment.reference,
            payment.transaction_id,
        ) == before

        assert payment.transaction.id == transaction_id
        assert transaction.payment.id == payment_id

        invoice = db.get(Invoice, invoice_id)
        link = db.get(InvoicePaymentLink, link_id)

        assert invoice is not None
        assert invoice.status == InvoiceStatus.paid
        assert invoice.total == payment.amount
        assert link is not None
        assert link.invoice_id == invoice_id
        assert link.payment_id == payment_id
        assert link.bar_id == bar_id
        assert link.payment.transaction.id == transaction_id
        assert len(invoice.payment_links) == 1

    assert transaction_count(env) == 2


def test_reupload_previously_corrected_pdf(env, pdf_content):
    client, factory, headers, bar_id, _ = env

    draft = create_draft(env, pdf_content)
    document_id = draft["document"]["id"]
    row_id = draft["rows"][0]["id"]
    draft_url = f"{BASE}/{draft['id']}"

    response = client.patch(
        f"{draft_url}/rows/{row_id}",
        headers=headers,
        json={
            "version": 1,
            "description": "Pagamento Torrefazione Torino corretto",
            "amount": "-137.50",
        },
    )
    assert response.status_code == 200, response.text

    response = client.post(
        f"{draft_url}/confirm",
        headers=headers,
        json={
            "version": 2,
            "review_acknowledged": True,
        },
    )
    assert response.status_code == 200, response.text
    confirmed = response.json()

    def transaction_snapshot():
        with factory() as db:
            return [
                (
                    t.id,
                    t.date,
                    t.description,
                    t.amount,
                    t.document_id,
                )
                for t in db.scalars(
                    select(Transaction).where(
                        Transaction.bar_id == bar_id
                    ).order_by(Transaction.id)
                ).all()
            ]

    before = transaction_snapshot()
    assert len(before) == 2

    assert any(
        item[2] == "Pagamento Torrefazione Torino corretto"
        and str(item[3]) == "-137.50"
        for item in before
    )

    previous_document_id = document_id

    for _ in range(2):
        response = client.delete(
            f"/documents/{previous_document_id}",
            headers=headers,
        )
        assert response.status_code == 200, response.text

        response = client.post(
            BASE,
            headers=headers,
            files={
                "file": (
                    "ricaricato.pdf",
                    pdf_content,
                    "application/pdf",
                )
            },
            data={
                "month": "2026-07",
                "auto_import": "true",
            },
        )

        assert response.status_code == 201, response.text
        uploaded = response.json()

        assert uploaded["status"] == "confirmed"
        assert uploaded["document"]["id"] != previous_document_id

        result = uploaded["confirmation_result"]
        assert result["previously_confirmed"] is True
        assert result["imported_rows"] == 0
        assert result["skipped_rows"] == 2
        assert "previous_confirmation_draft_id" not in result

        for old_row, new_row in zip(
            confirmed["rows"], uploaded["rows"]
        ):
            assert old_row["id"] != new_row["id"]

            for key in (
                "position",
                "booking_date",
                "value_date",
                "description",
                "amount",
                "original_values",
                "flags",
                "is_deleted",
            ):
                assert old_row[key] == new_row[key]

        assert len(uploaded["rows"]) == len(confirmed["rows"])
        assert transaction_snapshot() == before

        with factory() as db:
            old_document = db.get(Document, previous_document_id)
            new_draft = db.get(BankImportDraft, uploaded["id"])

            assert old_document.deleted_at is not None
            assert old_document.deleted_by_user_id is not None
            assert new_draft.document_deleted_at is None

            assert (
                new_draft.confirmation_result[
                    "previous_confirmation_draft_id"
                ] == draft["id"]
            )

        listing = client.get(BASE, params={"status": "all"})
        assert listing.status_code == 200, listing.text

        item = next(
            item for item in listing.json()["items"]
            if item["id"] == uploaded["id"]
        )

        assert (
            "previous_confirmation_draft_id"
            not in item["confirmation_result"]
        )

        previous_document_id = uploaded["document"]["id"]

    assert client.get(draft_url).status_code == 404

    response = upload(env, pdf_content)
    assert response.status_code == 409, response.text
    assert transaction_snapshot() == before


@pytest.mark.parametrize(
    "permissions,expected_status",
    [
        (["documents.view_own", "documents.upload"], 409),
        (["documents.view_all", "documents.upload"], 201),
    ],
)
def test_bank_reupload_confirmed_staff_permissions(
    env, pdf_content, permissions, expected_status
):
    client, factory, headers, _, _ = env

    draft = create_draft(env, pdf_content)
    document_id = draft["document"]["id"]

    response = client.post(
        f"{BASE}/{draft['id']}/confirm",
        headers=headers,
        json={
            "version": 1,
            "review_acknowledged": True,
        },
    )
    assert response.status_code == 200, response.text

    response = client.delete(
        f"/documents/{document_id}",
        headers=headers,
    )
    assert response.status_code == 200, response.text

    create_staff(env, permissions)
    staff = staff_login(env)

    response = upload(staff, pdf_content)
    assert response.status_code == expected_status, response.text

    if expected_status == 201:
        uploaded = response.json()

        assert uploaded["id"] != draft["id"]
        assert uploaded["document"]["id"] != document_id
        assert uploaded["status"] == "confirmed"

        result = uploaded["confirmation_result"]
        assert result["previously_confirmed"] is True
        assert result["imported_rows"] == 0
        assert "previous_confirmation_draft_id" not in result

    assert staff[0].get(
        f"{BASE}/{draft['id']}"
    ).status_code in (403, 404)

    with factory() as db:
        document = db.get(Document, document_id)
        assert document.deleted_at is not None
        assert document.deleted_by_user_id is not None

    assert transaction_count(env) == 2
