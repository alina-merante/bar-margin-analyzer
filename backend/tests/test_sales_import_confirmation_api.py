import datetime as dt
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.models import (
    Bar,
    DailyCashClosure,
    Document,
    MembershipRole,
    Product,
    SaleLine,
    SalesImportDraft,
    SalesImportDraftRow,
    User,
    UserBarMembership,
)
from app.models.sales_import import SalesImport, SalesImportLine
from app.models.sales_import_draft import SalesImportOverlapDecision

from test_bank_import_draft_api import create_staff, staff_login
from test_documents_cash_month import (
    ALLOWED_ORIGIN,
    TEST_PASSWORD,
    authenticated_bank_import_environment,  # noqa: F401 - fixture
)
from test_operational_tenant_scope import login, select_bar
from test_sales_import_draft_api import (
    BASE,
    DUPLICATE_FLAG,
    create_draft,
    csv_bytes,
    env,  # noqa: F401 - fixture
    patch_row,
    row_url,
    seed_extraction,
    seed_flags,
    upload,
)


CONFIRM_BODY = (
    "Caffè;101;2,5000;12,50\n"
    "Brioche;;1,2345;\n"
    "Caffè;101;2,5000;12,50\n"
)
SINGLE_CAFFE = "Caffè;101;2,5000;12,50\n"
OTHER_DAY_BODY = "Tè;5;1;4,00\nCaffè;101;1;2,00\n"


def scope(env, draft, scopes):
    """Applica uno scope a ogni riga: giorno, periodo o esclusione."""
    client, _, headers, _, _ = env

    for index, item in enumerate(scopes):
        if item[0] == "day":
            body = {"sale_date": item[1]}
            response = patch_row(env, draft, draft["version"], index=index, **body)
        elif item[0] == "period":
            body = {"period_start": item[1], "period_end": item[2]}
            response = patch_row(env, draft, draft["version"], index=index, **body)
        else:
            response = client.post(
                f"{row_url(draft, index)}/exclude",
                headers=headers,
                json={"version": draft["version"]},
            )

        assert response.status_code == 200, response.text
        draft = response.json()

    return draft


def confirm(env, draft, version=None, decisions=None):
    client, _, headers, _, _ = env
    return client.post(
        f"{BASE}/{draft['id']}/confirm",
        headers=headers,
        json={
            "version": draft["version"] if version is None else version,
            "overlap_decisions": decisions or [],
        },
    )


def confirmed_import(factory, draft_id):
    with factory() as db:
        return db.scalar(
            select(SalesImport).where(SalesImport.draft_id == draft_id)
        )


def import_lines(factory, import_id):
    with factory() as db:
        return [
            {
                "position": line.position,
                "granularity": line.granularity,
                "sale_date": line.sale_date,
                "period_start": line.period_start,
                "period_end": line.period_end,
                "quantity": line.quantity,
                "total": line.total,
                "original_values": line.original_values,
                "product_name": line.product_name,
            }
            for line in db.scalars(
                select(SalesImportLine)
                .where(SalesImportLine.import_id == import_id)
                .order_by(SalesImportLine.position)
            ).all()
        ]


def active_import_count(factory, bar_id):
    with factory() as db:
        return len(db.scalars(
            select(SalesImport.id).where(
                SalesImport.bar_id == bar_id,
                SalesImport.status == "active",
            )
        ).all())


def draft_status(factory, draft_id):
    with factory() as db:
        draft = db.get(SalesImportDraft, draft_id)
        return draft.status, draft.version


def test_confirmation_keeps_null_revenue_precision_periods_and_duplicates(env):
    _, factory, _, bar_id, _ = env
    created = create_draft(env, csv_bytes(CONFIRM_BODY))
    originals = [row["original_values"] for row in created["rows"]]

    draft = scope(env, created, [
        ("day", "2026-07-02"),
        ("period", "2026-07-01", "2026-07-31"),
        ("day", "2026-07-02"),
    ])

    response = confirm(env, draft)

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "confirmed"

    sales_import = confirmed_import(factory, created["id"])
    assert sales_import.status == "active"
    assert sales_import.bar_id == bar_id

    lines = import_lines(factory, sales_import.id)
    assert [line["position"] for line in lines] == [1, 2, 3]

    assert lines[0]["granularity"] == "day"
    assert lines[0]["sale_date"].isoformat() == "2026-07-02"
    assert lines[0]["total"] == Decimal("12.50")

    assert lines[1]["granularity"] == "period"
    assert lines[1]["sale_date"] is None
    assert lines[1]["period_start"].isoformat() == "2026-07-01"
    assert lines[1]["period_end"].isoformat() == "2026-07-31"
    assert lines[1]["total"] is None
    assert lines[1]["quantity"] == Decimal("1.2345")

    # Le righe identiche restano tutte e tre: nessuna deduplica automatica.
    assert lines[0]["product_name"] == lines[2]["product_name"] == "Caffè"
    assert lines[0]["quantity"] == lines[2]["quantity"] == Decimal("2.5")
    for source, original, reviewed, line in zip(
        created["rows"], originals, draft["rows"], lines, strict=True
    ):
        values = reviewed["original_values"]

        # I dati grezzi originali devono restare invariati.
        assert {
            key: value for key, value in values.items()
            if key != "extracted_fields"
        } == original

        # Lo snapshot conserva i valori precedenti alla revisione.
        extracted = values["extracted_fields"]

        for field in (
            "product_name", "plu_code", "granularity",
            "sale_date", "period_start", "period_end"
        ):
            assert extracted[field] == source[field]

        for field in ("quantity", "total"):
            if source[field] is None:
                assert extracted[field] is None
            else:
                assert Decimal(extracted[field]) == Decimal(source[field])

        # Il ledger conserva integralmente i dati della bozza.
        assert line["original_values"] == values

    assert draft_status(factory, created["id"])[0] == "confirmed"

    with factory() as db:
        stored = db.get(SalesImportDraft, created["id"])
        assert stored.confirmation_result["imported_rows"] == 3
        assert stored.confirmation_result["replaced_import_ids"] == []
        document = db.get(Document, stored.document_id)
        assert document.status == "Elaborato"


@pytest.mark.parametrize("mode, code", [
    ("unscoped", "invalid_rows"),
    ("flag", "unresolved_anomalies"),
    ("partial", "ocr_pages_missing"),
    ("ocr_required", "ocr_pages_missing"),
])
def test_confirmation_blocks_invalid_or_unreviewed_drafts(env, mode, code):
    _, factory, _, _, _ = env
    draft = create_draft(env, csv_bytes(SINGLE_CAFFE))

    if mode != "unscoped":
        draft = scope(env, draft, [("day", "2026-07-02")])
    if mode == "flag":
        seed_flags(env, draft, [dict(DUPLICATE_FLAG)])
    if mode in {"partial", "ocr_required"}:
        seed_extraction(env, draft, mode, [2])

    response = confirm(env, draft)

    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == code
    assert confirmed_import(factory, draft["id"]) is None
    assert draft_status(factory, draft["id"]) == ("pending", draft["version"])


def test_confirmation_requires_current_version_and_is_not_repeatable(env):
    _, factory, _, bar_id, _ = env
    draft = scope(env, create_draft(env, csv_bytes(SINGLE_CAFFE)), [("day", "2026-07-02")])

    stale = confirm(env, draft, version=draft["version"] + 5)
    assert stale.status_code == 409, stale.text
    assert confirmed_import(factory, draft["id"]) is None

    first = confirm(env, draft)
    assert first.status_code == 200, first.text

    repeated = confirm(env, draft)
    assert repeated.status_code == 409, repeated.text
    assert active_import_count(factory, bar_id) == 1


def test_repeat_confirmation_from_another_session_of_same_bar_is_rejected(env):
    _, factory, _, bar_id, _ = env
    draft = scope(env, create_draft(env, csv_bytes(SINGLE_CAFFE)), [("day", "2026-07-02")])
    assert confirm(env, draft).status_code == 200

    # Sessione separata (client proprio) dello stesso bar, con la stessa versione.
    with TestClient(env[0].app) as other:
        csrf = login(other, "bank-import@example.test")
        assert select_bar(other, bar_id, csrf).status_code == 200
        headers = {"Origin": ALLOWED_ORIGIN, "X-CSRF-Token": csrf}

        response = other.post(
            f"{BASE}/{draft['id']}/confirm",
            headers=headers,
            json={"version": draft["version"], "overlap_decisions": []},
        )

    assert response.status_code == 409, response.text
    assert active_import_count(factory, bar_id) == 1


def test_failed_confirmation_rolls_back_ledger_lines_and_draft(env, monkeypatch):
    _, factory, _, _, _ = env
    draft = scope(env, create_draft(env, csv_bytes(CONFIRM_BODY)), [
        ("day", "2026-07-02"), ("period", "2026-07-01", "2026-07-31"), ("day", "2026-07-02"),
    ])


    from app.routers import sales_imports

    def fail(*_args, **_kwargs):
        raise RuntimeError("errore simulato")

    monkeypatch.setattr(sales_imports, "draft_to_dict", fail)

    with pytest.raises(RuntimeError):
        confirm(env, draft)

    with factory() as db:
        assert db.scalar(select(SalesImport.id).limit(1)) is None
        assert db.scalar(select(SalesImportLine.id).limit(1)) is None
        stored = db.get(SalesImportDraft, draft["id"])
        assert stored.status == "pending"
        assert stored.version == draft["version"]
        assert db.get(Document, stored.document_id).status != "Elaborato"


def test_same_file_cannot_be_reimported_after_confirmation(env):
    _, factory, _, bar_id, _ = env
    draft = scope(env, create_draft(env, csv_bytes(SINGLE_CAFFE)), [("day", "2026-07-02")])
    assert confirm(env, draft).status_code == 200

    response = upload(env, csv_bytes(SINGLE_CAFFE), filename="altro.csv")

    assert response.status_code == 409, response.text
    assert active_import_count(factory, bar_id) == 1


@pytest.mark.parametrize("owner, blocks", [
    ("bar", True),
    ("null", False),
    ("other", False),
])
def test_legacy_sales_block_only_when_they_belong_to_active_bar(env, owner, blocks):
    client, factory, headers, bar_id, _ = env
    draft = scope(env, create_draft(env, csv_bytes(OTHER_DAY_BODY)), [
        ("day", "2026-07-02"), ("day", "2026-07-03"),
    ])

    with factory() as db:
        if owner == "other":
            other_bar = Bar(name="Altro bar storico")
            db.add(other_bar)
            db.flush()
            owner_id = other_bar.id
        else:
            owner_id = bar_id if owner == "bar" else None

        product = Product(name="Storico", bar_id=owner_id)
        db.add(product)
        db.flush()
        db.add(SaleLine(
            bar_id=owner_id,
            date=dt.date(2026, 7, 2),
            product_id=product.id,
            qty=Decimal("1"),
            total=Decimal("4.00"),
        ))
        db.commit()

    response = confirm(env, draft)

    if blocks:
        assert response.status_code == 409, response.text
        assert response.json()["detail"]["code"] == "legacy_sales_conflict"
        assert response.json()["detail"]["rows"] == [1]

        draft = scope(env, draft, [("exclude",)])
        response = confirm(env, draft)
        expected_dates = ["2026-07-03"]
    else:
        expected_dates = ["2026-07-02", "2026-07-03"]

    assert response.status_code == 200, response.text
    lines = import_lines(factory, confirmed_import(factory, draft["id"]).id)
    assert [line["sale_date"].isoformat() for line in lines] == expected_dates


def test_daily_cash_closure_coexists_with_plu_report_on_same_day(env):
    _, factory, _, bar_id, _ = env
    with factory() as db:
        db.add(DailyCashClosure(
            bar_id=bar_id,
            date=dt.date(2026, 7, 2),
            total_amount=Decimal("10.00"),
        ))
        db.commit()

    draft = scope(env, create_draft(env, csv_bytes(SINGLE_CAFFE)), [("day", "2026-07-02")])

    response = confirm(env, draft)

    assert response.status_code == 200, response.text
    assert confirmed_import(factory, draft["id"]).status == "active"
    with factory() as db:
        closures = db.scalars(select(DailyCashClosure.id).where(
            DailyCashClosure.bar_id == bar_id,
            DailyCashClosure.date == dt.date(2026, 7, 2),
        )).all()
        assert len(closures) == 1


@pytest.mark.parametrize("first_scope", [
    ("day", "2026-07-02"),
    ("period", "2026-07-01", "2026-07-31"),
])
def test_overlap_with_previous_import_needs_explicit_exclusion(env, first_scope):
    _, factory, _, bar_id, _ = env
    first = scope(env, create_draft(env, csv_bytes(SINGLE_CAFFE)), [first_scope])
    assert confirm(env, first).status_code == 200
    previous = confirmed_import(factory, first["id"]).id

    second = scope(env, create_draft(env, csv_bytes(OTHER_DAY_BODY)), [
        ("day", "2026-07-02"), ("day", "2026-08-03"),
    ])

    missing = confirm(env, second)
    assert missing.status_code == 409, missing.text
    assert missing.json()["detail"]["code"] == "overlap_decision_required"
    assert missing.json()["detail"]["imports"] == [previous]

    wrong = confirm(env, second, decisions=[
        {"import_id": previous, "decision": "exclude_overlapping_rows"},
    ])
    assert wrong.status_code == 409, wrong.text
    assert wrong.json()["detail"]["code"] == "overlap_with_active_rows"

    second = scope(env, second, [("exclude",)])
    response = confirm(env, second, decisions=[
        {"import_id": previous, "decision": "exclude_overlapping_rows"},
    ])

    assert response.status_code == 200, response.text
    assert active_import_count(factory, bar_id) == 2
    assert len(import_lines(factory, previous)) == 1

    with factory() as db:
        decision = db.scalar(select(SalesImportOverlapDecision).where(
            SalesImportOverlapDecision.draft_id == second["id"],
        ))
        assert decision.conflicting_import_id == previous
        assert decision.decision == "exclude_overlapping_rows"
        assert decision.draft_version == second["version"]


def test_replacement_voids_compatible_previous_import_and_keeps_trace(env):
    _, factory, _, bar_id, _ = env
    first = scope(env, create_draft(env, csv_bytes(SINGLE_CAFFE)), [("day", "2026-07-02")])
    assert confirm(env, first).status_code == 200
    previous = confirmed_import(factory, first["id"]).id

    second = scope(env, create_draft(env, csv_bytes("Caffè;101;3,0000;6,00\n")), [("day", "2026-07-02")])

    assert db_status(factory, previous) == "active"

    response = confirm(env, second, decisions=[
        {"import_id": previous, "decision": "replace_conflicting_import"},
    ])
    assert response.status_code == 200, response.text

    assert active_import_count(factory, bar_id) == 1

    with factory() as db:
        old = db.get(SalesImport, previous)
        assert old.status == "voided"
        assert old.voided_at is not None
        assert old.void_reason
        assert old.voided_by_user_id is not None
        assert db.get(SalesImport, confirmed_import(factory, second["id"]).id).status == "active"
        decision = db.scalar(select(SalesImportOverlapDecision).where(
            SalesImportOverlapDecision.draft_id == second["id"],
        ))
        assert decision.decision == "replace_conflicting_import"

    # Le righe della importazione sostituita restano per tracciabilità.
    assert len(import_lines(factory, previous)) == 1


def test_replacement_is_blocked_when_a_previous_product_is_not_covered(env):
    _, factory, _, bar_id, _ = env
    first = scope(env, create_draft(env, csv_bytes(OTHER_DAY_BODY)), [
        ("day", "2026-07-02"), ("day", "2026-07-02"),
    ])
    assert confirm(env, first).status_code == 200
    previous = confirmed_import(factory, first["id"]).id

    second = scope(env, create_draft(env, csv_bytes(SINGLE_CAFFE)), [("day", "2026-07-02")])
    response = confirm(env, second, decisions=[
        {"import_id": previous, "decision": "replace_conflicting_import"},
    ])

    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "replacement_not_compatible"
    assert db_status(factory, previous) == "active"
    assert draft_status(factory, second["id"])[0] == "pending"
    assert active_import_count(factory, bar_id) == 1


def test_replacement_is_blocked_when_previous_import_has_uncovered_sales(env):
    _, factory, _, bar_id, _ = env
    first = scope(env, create_draft(env, csv_bytes(OTHER_DAY_BODY)), [
        ("day", "2026-07-02"), ("day", "2026-07-03"),
    ])
    assert confirm(env, first).status_code == 200
    previous = confirmed_import(factory, first["id"]).id

    second = scope(env, create_draft(env, csv_bytes("Tè;5;1;4,00\n")), [("day", "2026-07-02")])
    response = confirm(env, second, decisions=[
        {"import_id": previous, "decision": "replace_conflicting_import"},
    ])

    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "replacement_not_compatible"
    assert db_status(factory, previous) == "active"
    assert draft_status(factory, second["id"])[0] == "pending"
    assert active_import_count(factory, bar_id) == 1


def db_status(factory, import_id):
    with factory() as db:
        return db.get(SalesImport, import_id).status


def test_overlap_decisions_are_validated(env):
    _, factory, _, _, _ = env
    first = scope(env, create_draft(env, csv_bytes(SINGLE_CAFFE)), [("day", "2026-07-02")])
    assert confirm(env, first).status_code == 200
    previous = confirmed_import(factory, first["id"]).id

    second = scope(env, create_draft(env, csv_bytes("Tè;5;1;4,00\n")), [("day", "2026-07-02")])
    cases = [
        [{"import_id": 999999, "decision": "exclude_overlapping_rows"}],
        [
            {"import_id": previous, "decision": "replace_conflicting_import"},
            {"import_id": previous, "decision": "exclude_overlapping_rows"},
        ],
        [{"import_id": previous, "decision": "delete_everything"}],
    ]

    for decisions in cases:
        response = confirm(env, second, decisions=decisions)
        assert response.status_code == 422, (decisions, response.text)

    assert draft_status(factory, second["id"])[0] == "pending"
    assert db_status(factory, previous) == "active"


@pytest.mark.parametrize("permissions, status", [
    ([], 403),
    (["documents.view_all", "documents.edit"], 403),
    (["documents.view_all", "documents.review"], 200),
])
def test_confirmation_follows_review_permission(env, permissions, status):
    _, factory, _, _, _ = env
    draft = scope(env, create_draft(env, csv_bytes(SINGLE_CAFFE)), [("day", "2026-07-02")])
    create_staff(env, permissions)
    staff = staff_login(env)

    response = confirm(staff, draft)

    assert response.status_code == status, response.text


def test_confirmation_requires_csrf_and_is_bar_scoped(env):
    client, factory, headers, bar_id, _ = env
    draft = scope(env, create_draft(env, csv_bytes(SINGLE_CAFFE)), [("day", "2026-07-02")])

    no_csrf = client.post(
        f"{BASE}/{draft['id']}/confirm",
        headers={"Origin": ALLOWED_ORIGIN},
        json={"version": draft["version"], "overlap_decisions": []},
    )
    assert no_csrf.status_code == 403, no_csrf.text

    with factory() as db:
        owner = db.scalar(select(User).where(User.email == "bank-import@example.test"))
        second_bar = Bar(name="Second PLU confirm bar")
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
    assert select_bar(client, second_bar_id, csrf).status_code == 200
    assert confirm(env, draft).status_code == 404

    assert select_bar(client, bar_id, csrf).status_code == 200
    assert draft_status(factory, draft["id"])[0] == "pending"


def test_product_from_another_bar_blocks_confirmation(env):
    _, factory, _, bar_id, _ = env
    draft = scope(env, create_draft(env, csv_bytes(SINGLE_CAFFE)), [("day", "2026-07-02")])

    with factory() as db:
        other = Bar(name="Other product bar")
        db.add(other)
        db.flush()
        product = Product(name="Altro bar", bar_id=other.id)
        db.add(product)
        db.flush()
        row = db.scalar(select(SalesImportDraftRow).where(
            SalesImportDraftRow.draft_id == draft["id"],
        ))
        row.product_id = product.id
        db.commit()

    response = confirm(env, draft)

    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "product_not_in_bar"
    assert confirmed_import(factory, draft["id"]) is None


@pytest.mark.parametrize(
    "authenticated_bank_import_environment",
    [True],
    indirect=True,
)
@pytest.mark.parametrize(
    "scenario", [
        "same_draft", "overlapping_drafts", "legacy_vs_plu",
    ],
)
def test_concurrent_confirmation_on_postgresql_confirms_once(
    env, scenario,
):
    first, factory, headers, bar_id, _ = env
    first_csrf = headers["X-CSRF-Token"]
    env_tuple = env
    draft = scope(env_tuple, create_draft(env_tuple, csv_bytes(SINGLE_CAFFE)), [("day", "2026-07-02")])

    second_draft = draft
    if scenario == "legacy_vs_plu":
        second_draft = None
    elif scenario == "overlapping_drafts":
        second_draft = scope(
            env_tuple,
            create_draft(env_tuple, csv_bytes("Caffè;101;3;15,00\n")),
            [("day", "2026-07-02")],
        )

    with TestClient(first.app) as second:
        csrf = second.get("/auth/csrf").json()["csrf_token"]
        login = second.post(
            "/auth/login",
            headers={"Origin": ALLOWED_ORIGIN, "X-CSRF-Token": csrf},
            json={"email": "bank-import@example.test", "password": TEST_PASSWORD},
        )
        assert login.status_code == 200
        second_csrf = login.json()["csrf_token"]

        active = second.put(
            "/auth/active-bar",
            headers={"Origin": ALLOWED_ORIGIN, "X-CSRF-Token": second_csrf},
            json={"bar_id": bar_id},
        )
        assert active.status_code == 200
        second.headers["X-Expected-Bar-ID"] = str(bar_id)

        barrier = Barrier(2)

        def attempt(item):
            client, token, target = item
            barrier.wait(timeout=15)
            if target is None:
                return client.post(
                    "/imports/pos-csv",
                    headers={"Origin": ALLOWED_ORIGIN, "X-CSRF-Token": token},
                    files={"file": (
                        "legacy.csv",
                        b"date,product,qty,total\n2026-07-02,Caffe,2,4.00\n",
                        "text/csv",
                    )},
                )
            return client.post(
                f"{BASE}/{target['id']}/confirm",
                headers={"Origin": ALLOWED_ORIGIN, "X-CSRF-Token": token},
                json={"version": target["version"], "overlap_decisions": []},
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(attempt, [
                (first, first_csrf, draft),
                (second, second_csrf, second_draft),
            ]))

    statuses = [response.status_code for response in responses]
    assert sorted(statuses) == [200, 409], [
        response.text for response in responses
    ]

    rejected = next(
        response for response in responses
        if response.status_code == 409
    )

    if scenario == "overlapping_drafts":
        assert rejected.json()["detail"]["code"] == "overlap_decision_required"

    if scenario == "legacy_vs_plu":
        expected = (
            "plu_sales_conflict"
            if statuses[0] == 200
            else "legacy_sales_conflict"
        )
        assert rejected.json()["detail"]["code"] == expected

    if scenario == "legacy_vs_plu":
        with factory() as db:
            legacy_count = len(db.scalars(select(SaleLine.id).where(
                SaleLine.bar_id == bar_id
            )).all())

        if statuses[0] == 200:
            assert active_import_count(factory, bar_id) == 1
            assert legacy_count == 0
            assert draft_status(factory, draft["id"])[0] == "confirmed"
        else:
            assert active_import_count(factory, bar_id) == 0
            assert legacy_count == 1
            assert draft_status(factory, draft["id"])[0] == "pending"
        return

    assert active_import_count(factory, bar_id) == 1
    if scenario == "overlapping_drafts":
        assert sorted([
            draft_status(factory, draft["id"])[0],
            draft_status(factory, second_draft["id"])[0],
        ]) == ["confirmed", "pending"]
    else:
        assert draft_status(factory, draft["id"])[0] == "confirmed"


def test_overlap_multiple_previous_imports(env):
    _, factory, _, bar_id, _ = env

    previous = []

    for day, body in [
        ("2026-07-02", SINGLE_CAFFE),
        ("2026-07-03", "Caffè;101;3;15,00\n"),
    ]:
        draft = scope(env, create_draft(env, csv_bytes(body)), [("day", day)])
        response = confirm(env, draft)
        assert response.status_code == 200, response.text
        previous.append(confirmed_import(factory, draft["id"]).id)

    draft = scope(
        env,
        create_draft(env, csv_bytes(OTHER_DAY_BODY)),
        [
            ("period", "2026-07-01", "2026-07-10"),
            ("day", "2026-07-15"),
        ],
    )

    response = confirm(env, draft)

    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "overlap_decision_required"
    assert set(response.json()["detail"]["imports"]) == set(previous)

    draft = scope(env, draft, [
        ("exclude",),
        ("day", "2026-07-15"),
    ])

    response = confirm(env, draft, decisions=[
        {
            "import_id": previous[0],
            "decision": "exclude_overlapping_rows",
        },
    ])
    assert response.status_code == 409, response.text
    assert active_import_count(factory, bar_id) == 2

    response = confirm(env, draft, decisions=[
        {"import_id": item, "decision": "exclude_overlapping_rows"}
        for item in previous
    ])

    assert response.status_code == 200, response.text
    assert active_import_count(factory, bar_id) == 3

    for item in previous:
        assert db_status(factory, item) == "active"


@pytest.mark.parametrize("start, expected", [
    ("2026-07-11", 200),
    ("2026-07-10", 409),
])
def test_adjacent_periods_and_inclusive_boundaries(env, start, expected):
    _, factory, _, bar_id, _ = env

    first = scope(
        env,
        create_draft(env, csv_bytes(SINGLE_CAFFE)),
        [("period", "2026-07-01", "2026-07-10")],
    )
    assert confirm(env, first).status_code == 200

    second = scope(
        env,
        create_draft(env, csv_bytes("Caffè;101;3;15,00\n")),
        [("period", start, "2026-07-20")],
    )

    response = confirm(env, second)

    assert response.status_code == expected, response.text
    assert active_import_count(factory, bar_id) == (
        2 if expected == 200 else 1
    )


def test_rollback_replacement_preserves_previous_import(env, monkeypatch):
    _, factory, _, bar_id, _ = env

    first = scope(env, create_draft(env, csv_bytes(SINGLE_CAFFE)),
                  [("day", "2026-07-02")])
    assert confirm(env, first).status_code == 200

    previous = confirmed_import(factory, first["id"]).id
    original_lines = import_lines(factory, previous)

    second = scope(
        env,
        create_draft(env, csv_bytes("Caffè;101;3;15,00\n")),
        [("day", "2026-07-02")],
    )

    from app.routers import sales_imports

    def fail(*args, **kwargs):
        raise RuntimeError("Rollback sostituzione simulato")

    monkeypatch.setattr(sales_imports, "draft_to_dict", fail)

    with pytest.raises(RuntimeError):
        confirm(env, second, decisions=[
            {
                "import_id": previous,
                "decision": "replace_conflicting_import",
            },
        ])

    assert active_import_count(factory, bar_id) == 1
    assert db_status(factory, previous) == "active"
    assert import_lines(factory, previous) == original_lines
    assert confirmed_import(factory, second["id"]) is None
    assert draft_status(factory, second["id"]) == (
        "pending", second["version"]
    )

    with factory() as db:
        assert db.scalar(
            select(SalesImportOverlapDecision).where(
                SalesImportOverlapDecision.draft_id == second["id"]
            )
        ) is None


def test_confirmation_preserves_zero_and_negative_revenue(env):
    _, factory, _, _, _ = env

    body = "Caffè;101;1;0,00\nBrioche;102;1;-2,50\n"

    draft = scope(
        env,
        create_draft(env, csv_bytes(body)),
        [("day", "2026-07-02"), ("day", "2026-07-02")],
    )

    response = confirm(env, draft)
    assert response.status_code == 200, response.text

    imported = confirmed_import(factory, draft["id"])
    lines = import_lines(factory, imported.id)

    assert [line["total"] for line in lines] == [
        Decimal("0.00"), Decimal("-2.50")
    ]


@pytest.mark.parametrize("plu_scope", [
    ("day", "2026-07-10"),
    ("period", "2026-06-25", "2026-07-15"),
])
def test_legacy_upload_blocks_active_plu_overlap(env, plu_scope):
    client, factory, headers, bar_id, _ = env

    draft = scope(
        env,
        create_draft(env, csv_bytes(SINGLE_CAFFE)),
        [plu_scope],
    )
    assert confirm(env, draft).status_code == 200

    content = (
        "date,product,qty,total\n"
        "2026-08-01,Acqua,1,2.00\n"
        "2026-07-10,Caffe,2,4.00\n"
    )

    response = client.post(
        "/imports/pos-csv",
        headers=headers,
        files={"file": ("legacy.csv", content.encode(), "text/csv")},
    )

    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "plu_sales_conflict"
    assert response.json()["detail"]["dates"] == ["2026-07-10"]

    with factory() as db:
        assert db.scalar(select(SaleLine.id).where(
            SaleLine.bar_id == bar_id
        )) is None
        assert db.scalar(select(Product.id).where(
            Product.bar_id == bar_id,
            Product.name == "Acqua",
        )) is None

    allowed = client.post(
        "/imports/pos-csv",
        headers=headers,
        files={"file": (
            "legacy.csv",
            b"date,product,qty,total\n2026-08-01,Acqua,1,2.00\n",
            "text/csv",
        )},
    )

    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["imported_rows"] == 1
    assert active_import_count(factory, bar_id) == 1
