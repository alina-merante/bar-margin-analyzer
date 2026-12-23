import datetime as dt
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.models import (
    Bar, Product, SaleLine, SalesImportDraftRow,
    MembershipRole, User, UserBarMembership,
)
from test_operational_tenant_scope import select_bar
from app.models.sales_import import SalesImport, SalesImportLine
from app.routers.analytics import router as analytics_router
from test_documents_cash_month import authenticated_bank_import_environment  # noqa: F401
from test_sales_import_confirmation_api import (  # noqa: F401 - fixture
    SINGLE_CAFFE,
    confirm,
    create_draft,
    csv_bytes,
    env,
    scope,
)


@pytest.fixture
def ranking_env(env):  # noqa: F811 - fixture override
    env[0].app.include_router(analytics_router)
    return env


def legacy_sale(factory, bar_id, name, day, qty, total):
    with factory() as db:
        product = db.scalar(
            select(Product).where(Product.bar_id == bar_id, Product.name == name)
        )
        if product is None:
            product = Product(bar_id=bar_id, name=name)
            db.add(product)
            db.flush()
        db.add(SaleLine(
            bar_id=bar_id, product_id=product.id, date=dt.date.fromisoformat(day),
            qty=Decimal(qty), total=Decimal(total),
        ))
        db.commit()


def create_other_bar(factory):
    with factory() as db:
        bar = Bar(name="Bar Altro")
        db.add(bar)
        db.commit()
        return bar.id


def ranking(client, endpoint="top-products", month="2026-07"):
    response = client.get(f"/analytics/{endpoint}", params={"month": month})
    assert response.status_code == 200, response.text
    return response.json()


def names_and_quantities(payload, key="by_quantity"):
    return [(row["product"], row["quantity"]) for row in payload[key]]


def test_plu_and_legacy_sales_combine_only_for_active_imports_of_same_bar(ranking_env):
    client, factory, _, bar_id, _ = ranking_env
    other_bar_id = create_other_bar(factory)
    legacy_sale(factory, bar_id, "Tè", "2026-07-03", "3", "6.00")
    legacy_sale(factory, other_bar_id, "Tè", "2026-07-03", "100", "200.00")

    draft = scope(ranking_env, create_draft(ranking_env, csv_bytes(SINGLE_CAFFE)), [
        ("day", "2026-07-02"),
    ])
    assert confirm(ranking_env, draft).status_code == 200

    voided_draft = scope(
        ranking_env,
        create_draft(ranking_env, csv_bytes("Pane;7;1;3,00\n"), filename="pane.csv"),
        [("day", "2026-07-04")],
    )
    assert confirm(ranking_env, voided_draft).status_code == 200
    with factory() as db:
        voided = db.scalar(
            select(SalesImport).where(SalesImport.draft_id == voided_draft["id"])
        )
        voided.status = "voided"
        voided.voided_at = dt.datetime.now(dt.timezone.utc)
        voided.voided_by_user_id = voided.confirmed_by_user_id
        db.commit()

    payload = ranking(client)

    assert names_and_quantities(payload) == [("Tè", 3.0), ("Caffè", 2.5)]
    assert payload["by_quantity"][0]["identity"] == "product_id"
    assert payload["by_quantity"][1]["identity"] == "plu_code"
    assert payload["by_quantity"][1]["plu_code"] == "101"
    assert payload["by_quantity"][1]["revenue"] == 12.5
    assert payload["warnings"] == []


def test_different_plu_codes_with_same_name_are_not_merged(ranking_env):
    client, _, _, _, _ = ranking_env
    draft = scope(
        ranking_env,
        create_draft(ranking_env, csv_bytes("Caffè;101;1;2,00\nCaffè;102;4;8,00\n")),
        [("day", "2026-07-02"), ("day", "2026-07-02")],
    )
    assert confirm(ranking_env, draft).status_code == 200

    payload = ranking(client)

    assert [(row["plu_code"], row["quantity"], row["revenue"]) for row in payload["by_quantity"]] == [
        ("102", 4.0, 8.0), ("101", 1.0, 2.0),
    ]


def test_day_and_period_rows_keep_partial_and_null_revenue_as_null(ranking_env):
    client, _, _, _, _ = ranking_env
    draft = scope(
        ranking_env,
        create_draft(ranking_env, csv_bytes("Brioche;;1,2345;\nBrioche;;2;3,00\nAcqua;;5;\n")),
        [
            ("period", "2026-07-01", "2026-07-31"),
            ("day", "2026-07-05"),
            ("day", "2026-07-06"),
        ],
    )
    assert confirm(ranking_env, draft).status_code == 200

    payload = ranking(client)

    assert [(r["product"], r["quantity"], r["revenue"], r["revenue_incomplete"])
            for r in payload["by_quantity"]] == [
        ("Acqua", 5.0, None, False),
        ("Brioche", 3.2345, 3.0, True),
    ]
    assert names_and_quantities(payload, "by_revenue") == [("Brioche", 3.2345)]
    assert payload["warnings"] == [{"code": "revenue_incomplete", "count": 1}]


def test_period_crossing_months_is_excluded_and_reported(ranking_env):
    client, factory, _, bar_id, _ = ranking_env
    draft = scope(
        ranking_env,
        create_draft(ranking_env, csv_bytes("Caffè;101;1;2,00\nPane;;2;4,00\n")),
        [("day", "2026-07-02"), ("period", "2026-07-01", "2026-07-05")],
    )
    assert confirm(ranking_env, draft).status_code == 200
    with factory() as db:
        line = db.scalar(select(SalesImportLine).where(
            SalesImportLine.bar_id == bar_id, SalesImportLine.product_name == "Pane",
        ))
        line.period_start = dt.date(2026, 6, 28)
        db.commit()

    payload = ranking(client)

    assert names_and_quantities(payload) == [("Caffè", 1.0)]
    assert payload["warnings"] == [{"code": "period_crosses_months", "count": 1}]


def test_plu_row_overlapping_legacy_sale_is_excluded_and_legacy_is_kept(ranking_env):
    client, factory, _, bar_id, _ = ranking_env
    draft = scope(ranking_env, create_draft(ranking_env, csv_bytes(SINGLE_CAFFE)), [
        ("day", "2026-07-02"),
    ])
    assert confirm(ranking_env, draft).status_code == 200
    legacy_sale(factory, bar_id, "Tè", "2026-07-02", "1", "4.00")

    with factory() as db:
        product_id = db.scalar(select(Product.id).where(
            Product.bar_id == bar_id, Product.name == "Tè"
        ))

    payload = ranking(client)

    assert payload["by_quantity"] == [
        {"rank": 1, "product": "Tè", "quantity": 1.0, "revenue": 4.0,
         "identity": "product_id", "plu_code": None,
         "product_key": f"product_id:{product_id}",
         "revenue_incomplete": False},
    ]
    assert payload["warnings"] == [{"code": "plu_overlaps_legacy", "count": 1}]


def test_zero_and_negative_revenue_are_kept_in_revenue_ranking(ranking_env):
    client, factory, _, bar_id, _ = ranking_env
    legacy_sale(factory, bar_id, "Tè", "2026-07-05", "3", "6.00")
    legacy_sale(factory, bar_id, "Omaggio", "2026-07-03", "1", "0.00")
    legacy_sale(factory, bar_id, "Reso", "2026-07-04", "-1", "-2.00")

    bottom = ranking(client, "bottom-products")
    top = ranking(client, "top-products")

    assert names_and_quantities(bottom, "by_revenue") == [
        ("Reso", -1.0), ("Omaggio", 1.0), ("Tè", 3.0),
    ]
    assert [row["revenue"] for row in top["by_revenue"]] == [6.0, 0.0, -2.0]


def test_month_boundaries_include_whole_month_days_only(ranking_env):
    client, factory, _, bar_id, _ = ranking_env
    draft = scope(ranking_env, create_draft(ranking_env, csv_bytes(SINGLE_CAFFE)), [
        ("day", "2026-07-31"),
    ])
    assert confirm(ranking_env, draft).status_code == 200
    legacy_sale(factory, bar_id, "Fuori", "2026-08-01", "9", "9.00")
    legacy_sale(factory, bar_id, "Prima", "2026-06-30", "9", "9.00")

    payload = ranking(client)

    assert names_and_quantities(payload) == [("Caffè", 2.5)]


def test_limit_is_applied_after_combining_both_sources(ranking_env):
    client, factory, _, bar_id, _ = ranking_env
    for quantity in range(1, 7):
        legacy_sale(factory, bar_id, f"L{quantity}", "2026-07-03", str(quantity), "1.00")
    body = "".join(f"P{q};{200 + q};{q};1,00\n" for q in range(7, 13))
    draft = scope(
        ranking_env,
        create_draft(ranking_env, csv_bytes(body)),
        [("day", "2026-07-02")] * 6,
    )
    assert confirm(ranking_env, draft).status_code == 200

    payload = ranking(client)

    assert [row["quantity"] for row in payload["by_quantity"]] == [
        float(q) for q in range(12, 2, -1)
    ]
    assert len(payload["by_revenue"]) == 10


def test_rankings_stable_order_and_overview(ranking_env):
    client, factory, _, bar_id, _ = ranking_env

    legacy_sale(factory, bar_id, "Caffe", "2026-07-01", "2", "4.00")
    legacy_sale(factory, bar_id, "CAFFE", "2026-07-01", "2", "4.00")

    top = ranking(client)
    bottom = ranking(client, "bottom-products")

    keys = [row["product_key"] for row in top["by_quantity"]]

    assert len(set(keys)) == 2
    assert keys == sorted(keys)
    assert top["by_quantity"] == bottom["by_quantity"]
    assert top["by_revenue"] == bottom["by_revenue"]

    response = client.get("/analytics/overview?month=2026-07")
    assert response.status_code == 200, response.text
    overview = response.json()

    assert overview["top_products_by_quantity"] == top["by_quantity"]
    assert overview["top_products_by_revenue"] == top["by_revenue"]
    assert overview["product_ranking_warnings"] == top["warnings"]


def test_rankings_merge_linked_product_across_sources(ranking_env):
    client, factory, _, bar_id, _ = ranking_env

    legacy_sale(factory, bar_id, "Caffè", "2026-07-01", "3", "6.00")

    draft = scope(
        ranking_env,
        create_draft(ranking_env, csv_bytes(SINGLE_CAFFE)),
        [("day", "2026-07-02")],
    )

    with factory() as db:
        product_id = db.scalar(select(Product.id).where(
            Product.bar_id == bar_id, Product.name == "Caffè"
        ))
        row = db.get(SalesImportDraftRow, draft["rows"][0]["id"])
        row.product_id = product_id
        db.commit()

    pnl_before = client.get("/analytics/pnl?month=2026-07").json()

    response = confirm(ranking_env, draft)
    assert response.status_code == 200, response.text

    rows = ranking(client)["by_quantity"]

    assert len(rows) == 1
    assert rows[0]["product_key"] == f"product_id:{product_id}"
    assert rows[0]["quantity"] == 5.5
    assert rows[0]["revenue"] == 18.5

    assert client.get("/analytics/pnl?month=2026-07").json() == pnl_before


def test_plu_rankings_isolated_between_bars(ranking_env):
    client, factory, headers, bar_id, _ = ranking_env

    other_bar = create_other_bar(factory)

    with factory() as db:
        owner = db.scalar(select(User).where(
            User.email == "bank-import@example.test"
        ))
        db.add(UserBarMembership(
            user_id=owner.id,
            bar_id=other_bar,
            role=MembershipRole.owner,
        ))
        db.commit()

    draft = scope(
        ranking_env,
        create_draft(ranking_env, csv_bytes(SINGLE_CAFFE)),
        [("day", "2026-07-02")],
    )
    assert confirm(ranking_env, draft).status_code == 200

    csrf = headers["X-CSRF-Token"]
    assert select_bar(client, other_bar, csrf).status_code == 200

    other = scope(
        ranking_env,
        create_draft(ranking_env, csv_bytes("Caffè;101;100;200,00\n")),
        [("day", "2026-07-02")],
    )
    assert confirm(ranking_env, other).status_code == 200
    assert names_and_quantities(ranking(client)) == [("Caffè", 100.0)]

    assert select_bar(client, bar_id, csrf).status_code == 200
    assert names_and_quantities(ranking(client)) == [("Caffè", 2.5)]
