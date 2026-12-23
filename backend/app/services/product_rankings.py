"""Classifiche prodotti del mese: vendite legacy (SaleLine) e righe PLU attive.

Le righe PLU appartengono solo a importazioni con stato "active". In caso di
sovrapposizione con vendite legacy dello stesso bar vince il legacy: le righe
PLU sovrapposte vengono escluse e segnalate. I periodi che non sono contenuti
per intero nel mese vengono esclusi e segnalati, senza ripartirne quantità o ricavi.
"""

import datetime as dt
from dataclasses import dataclass, field
from decimal import Decimal

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from app.models import Product, SaleLine
from app.models.sales_import import SalesImport, SalesImportLine

QUANTITY_QUANT = Decimal("0.0001")
REVENUE_QUANT = Decimal("0.01")
RANKING_LIMIT = 10

WARNING_PERIOD_CROSSES_MONTHS = "period_crosses_months"
WARNING_PLU_OVERLAPS_LEGACY = "plu_overlaps_legacy"
WARNING_REVENUE_INCOMPLETE = "revenue_incomplete"


@dataclass
class _Entry:
    product_key: str
    identity: str
    plu_code: str | None
    names: set[str] = field(default_factory=set)
    quantity: Decimal = Decimal("0")
    revenue: Decimal | None = None
    null_revenue_rows: int = 0

    @property
    def display_name(self) -> str:
        return min(self.names)

    @property
    def revenue_incomplete(self) -> bool:
        return self.revenue is not None and self.null_revenue_rows > 0


@dataclass
class ProductRankings:
    entries: dict[tuple[str, object], _Entry]
    warnings: list[dict]

    def by_quantity(self, order: str) -> list[dict]:
        sign = -1 if order == "desc" else 1
        ordered = sorted(self.entries.values(), key=lambda e: (sign * e.quantity, _tiebreak(e)))
        return _ranked(ordered[:RANKING_LIMIT])

    def by_revenue(self, order: str) -> list[dict]:
        sign = -1 if order == "desc" else 1
        with_revenue = [e for e in self.entries.values() if e.revenue is not None]
        ordered = sorted(with_revenue, key=lambda e: (sign * e.revenue, _tiebreak(e)))
        return _ranked(ordered[:RANKING_LIMIT])


def _dec(value) -> Decimal:
    return value if isinstance(value, Decimal) else Decimal(str(value))


def _normalize_name(name: str) -> str:
    return " ".join(name.split()).casefold()


def _tiebreak(entry: _Entry) -> tuple[str, str, str, str]:
    return (
        entry.display_name.casefold(),
        entry.identity,
        entry.plu_code or "",
        entry.product_key,
    )


def _accumulate(
    entries: dict, key: tuple[str, object], identity: str, plu_code: str | None,
    name: str, quantity, total,
) -> None:
    entry = entries.get(key)
    if entry is None:
        entry = entries[key] = _Entry(
            product_key=f"{key[0]}:{key[1]}",
            identity=identity,
            plu_code=plu_code,
        )
    entry.names.add(name)
    entry.quantity += _dec(quantity)
    if total is None:
        entry.null_revenue_rows += 1
    else:
        entry.revenue = (entry.revenue or Decimal("0")) + _dec(total)


def _item(entry: _Entry) -> dict:
    revenue = None
    if entry.revenue is not None:
        revenue = float(entry.revenue.quantize(REVENUE_QUANT))
    return {
        "product": entry.display_name,
        "quantity": float(entry.quantity.quantize(QUANTITY_QUANT)),
        "revenue": revenue,
        "identity": entry.identity,
        "product_key": entry.product_key,
        "plu_code": entry.plu_code,
        "revenue_incomplete": entry.revenue_incomplete,
    }


def _ranked(entries: list[_Entry]) -> list[dict]:
    return [{"rank": idx, **_item(entry)} for idx, entry in enumerate(entries, start=1)]


def _legacy_rows(db: Session, bar_id: int, start: dt.date, end: dt.date):
    return db.execute(
        select(SaleLine.date, SaleLine.qty, SaleLine.total, Product.id, Product.name)
        .join(Product, Product.id == SaleLine.product_id)
        .where(
            SaleLine.bar_id == bar_id,
            Product.bar_id == bar_id,
            SaleLine.date >= start,
            SaleLine.date < end,
        )
    ).all()


def _plu_rows(db: Session, bar_id: int, start: dt.date, end: dt.date):
    last_day = end - dt.timedelta(days=1)
    return db.execute(
        select(
            SalesImportLine.granularity,
            SalesImportLine.sale_date,
            SalesImportLine.period_start,
            SalesImportLine.period_end,
            SalesImportLine.plu_code,
            SalesImportLine.product_name,
            SalesImportLine.quantity,
            SalesImportLine.total,
            Product.id.label("linked_id"),
            Product.name.label("linked_name"),
        )
        .join(SalesImport, and_(
            SalesImport.id == SalesImportLine.import_id,
            SalesImport.bar_id == SalesImportLine.bar_id,
        ))
        .outerjoin(Product, and_(
            Product.id == SalesImportLine.product_id,
            Product.bar_id == bar_id,
        ))
        .where(
            SalesImport.bar_id == bar_id,
            SalesImportLine.bar_id == bar_id,
            SalesImport.status == "active",
            or_(
                and_(
                    SalesImportLine.granularity == "day",
                    SalesImportLine.sale_date >= start,
                    SalesImportLine.sale_date < end,
                ),
                and_(
                    SalesImportLine.granularity == "period",
                    SalesImportLine.period_start <= last_day,
                    SalesImportLine.period_end >= start,
                ),
            ),
        )
    ).all()


def _plu_identity(row) -> tuple[tuple[str, object], str, str | None, str]:
    """Identità: product_id, poi codice PLU, infine nome normalizzato."""
    if row.linked_id is not None:
        return ("product_id", row.linked_id), "product_id", None, row.linked_name
    if row.plu_code:
        return ("plu_code", row.plu_code), "plu_code", row.plu_code, row.product_name
    return ("name", _normalize_name(row.product_name)), "name", None, row.product_name


def build_product_rankings(
    db: Session, bar_id: int, start: dt.date, end: dt.date
) -> ProductRankings:
    """Aggrega legacy e PLU attive per il mese [start, end)."""
    last_day = end - dt.timedelta(days=1)
    entries: dict[tuple[str, object], _Entry] = {}

    legacy = _legacy_rows(db, bar_id, start, end)
    legacy_dates = {row.date for row in legacy}
    for row in legacy:
        _accumulate(
            entries, ("product_id", row.id), "product_id", None,
            row.name, row.qty, row.total,
        )

    crossing = 0
    overlapping = 0
    for row in _plu_rows(db, bar_id, start, end):
        if row.granularity == "period":
            if row.period_start < start or row.period_end > last_day:
                crossing += 1
                continue
            if any(row.period_start <= day <= row.period_end for day in legacy_dates):
                overlapping += 1
                continue
        elif row.sale_date in legacy_dates:
            overlapping += 1
            continue

        key, identity, plu_code, name = _plu_identity(row)
        _accumulate(entries, key, identity, plu_code, name, row.quantity, row.total)

    warnings = []
    if crossing:
        warnings.append({"code": WARNING_PERIOD_CROSSES_MONTHS, "count": crossing})
    if overlapping:
        warnings.append({"code": WARNING_PLU_OVERLAPS_LEGACY, "count": overlapping})
    incomplete = sum(1 for entry in entries.values() if entry.revenue_incomplete)
    if incomplete:
        warnings.append({"code": WARNING_REVENUE_INCOMPLETE, "count": incomplete})

    return ProductRankings(entries=entries, warnings=warnings)
