"""Import the public Brazilian Olist dataset from its extracted CSV files."""

import csv
from datetime import datetime
from pathlib import Path

from sqlalchemy import select

from .extensions import db
from .models import Company, Customer, DatasetImport, Order, OrderItem, Payment, Product, Review, Seller

OLIST_SOURCE_URL = "https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce"
_STATE_REGIONS = {
    "AC": "North",
    "AP": "North",
    "AM": "North",
    "PA": "North",
    "RO": "North",
    "RR": "North",
    "TO": "North",
    "AL": "Northeast",
    "BA": "Northeast",
    "CE": "Northeast",
    "MA": "Northeast",
    "PB": "Northeast",
    "PE": "Northeast",
    "PI": "Northeast",
    "RN": "Northeast",
    "SE": "Northeast",
    "DF": "Central-West",
    "GO": "Central-West",
    "MT": "Central-West",
    "MS": "Central-West",
    "ES": "Southeast",
    "MG": "Southeast",
    "RJ": "Southeast",
    "SP": "Southeast",
    "PR": "South",
    "RS": "South",
    "SC": "South",
}
OLIST_FILES = (
    "olist_customers_dataset.csv",
    "olist_orders_dataset.csv",
    "olist_order_items_dataset.csv",
    "olist_products_dataset.csv",
    "olist_sellers_dataset.csv",
    "olist_order_payments_dataset.csv",
    "olist_order_reviews_dataset.csv",
)


def _rows(path):
    with path.open(encoding="utf-8-sig", newline="") as file:
        yield from csv.DictReader(file)


def _value(row, key):
    return (row.get(key) or "").strip() or None


def _integer(row, key):
    value = _value(row, key)
    return int(value) if value is not None else None


def _number(row, key):
    value = _value(row, key)
    return float(value) if value is not None else None


def _datetime(row, key):
    value = _value(row, key)
    return datetime.fromisoformat(value) if value else None


def _chunks(rows, size=1000):
    batch = []
    for row in rows:
        batch.append(row)
        if len(batch) == size:
            yield batch
            batch = []
    if batch:
        yield batch


def _insert(table, rows):
    count = 0
    for batch in _chunks(rows):
        db.session.execute(table.insert(), batch)
        count += len(batch)
    return count


def _tenant_external_id(company_id, external_id):
    return f"{company_id}:{external_id}" if external_id else None


def _external_id_map(model, company_id):
    return dict(
        db.session.execute(
            select(model.external_id, model.id).where(model.company_id == company_id)
        ).all()
    )


def _require_parent(index, external_id, entity):
    if external_id not in index:
        raise ValueError(f"Olist {entity} references unknown external ID {external_id!r}")
    return index[external_id]


def import_olist_dataset(directory, company_id=None):
    """Import Olist CSVs into one tenant, namespacing source identifiers by company."""
    root = Path(directory)
    missing = [name for name in OLIST_FILES if not (root / name).is_file()]
    if missing:
        raise FileNotFoundError(
            f"Missing Olist CSV file(s) in {root}: {', '.join(missing)}"
        )

    if company_id is None:
        company = Company.query.filter_by(slug="legacy-workspace").first()
        if company is None:
            company = Company.query.filter_by(slug="test-workspace").first()
        if company is None:
            raise ValueError("Provide company_id to import Olist data into a tenant.")
        company_id = company.id
    elif Company.query.filter_by(id=company_id, is_active=True).first() is None:
        raise ValueError("The target company does not exist or is inactive.")

    if DatasetImport.query.filter_by(company_id=company_id).first() or any(
        model.query.filter_by(company_id=company_id).first()
        for model in (Customer, Order, Product, Seller, OrderItem, Payment, Review)
    ):
        raise ValueError(
            "Olist import requires an empty target company workspace."
        )

    counts = {}
    try:
        counts["customers"] = _insert(
            Customer.__table__,
            (
                {
                    "company_id": company_id,
                    "external_id": _tenant_external_id(company_id, _value(row, "customer_id")),
                    "customer_unique_id": _value(row, "customer_unique_id"),
                    "zip_code_prefix": _value(row, "customer_zip_code_prefix"),
                    "city": _value(row, "customer_city"),
                    "state": _value(row, "customer_state"),
                    "region": _STATE_REGIONS.get(_value(row, "customer_state")),
                }
                for row in _rows(root / "olist_customers_dataset.csv")
            ),
        )
        counts["products"] = _insert(
            Product.__table__,
            (
                {
                    "company_id": company_id,
                    "external_id": _tenant_external_id(company_id, _value(row, "product_id")),
                    "name": _value(row, "product_id"),
                    "category": _value(row, "product_category_name"),
                }
                for row in _rows(root / "olist_products_dataset.csv")
            ),
        )
        counts["sellers"] = _insert(
            Seller.__table__,
            (
                {
                    "company_id": company_id,
                    "external_id": _tenant_external_id(company_id, _value(row, "seller_id")),
                    "zip_code_prefix": _value(row, "seller_zip_code_prefix"),
                    "city": _value(row, "seller_city"),
                    "state": _value(row, "seller_state"),
                }
                for row in _rows(root / "olist_sellers_dataset.csv")
            ),
        )

        customer_ids = _external_id_map(Customer, company_id)
        counts["orders"] = _insert(
            Order.__table__,
            (
                _order_row(row, customer_ids, company_id)
                for row in _rows(root / "olist_orders_dataset.csv")
            ),
        )
        order_ids = _external_id_map(Order, company_id)
        product_ids = _external_id_map(Product, company_id)
        seller_ids = _external_id_map(Seller, company_id)
        counts["order_items"] = _insert(
            OrderItem.__table__,
            (
                _item_row(row, order_ids, product_ids, seller_ids, company_id)
                for row in _rows(root / "olist_order_items_dataset.csv")
            ),
        )
        counts["payments"] = _insert(
            Payment.__table__,
            (
                {
                    "company_id": company_id,
                    "order_id": _require_parent(
                        order_ids, _tenant_external_id(company_id, _value(row, "order_id")), "payment order"
                    ),
                    "sequence": _integer(row, "payment_sequential") or 1,
                    "payment_type": _value(row, "payment_type"),
                    "installments": _integer(row, "payment_installments"),
                    "value": _number(row, "payment_value"),
                }
                for row in _rows(root / "olist_order_payments_dataset.csv")
            ),
        )
        counts["reviews"] = _insert(
            Review.__table__,
            (
                {
                    "company_id": company_id,
                    "external_id": _tenant_external_id(company_id, _value(row, "review_id")),
                    "order_id": _require_parent(
                        order_ids, _tenant_external_id(company_id, _value(row, "order_id")), "review order"
                    ),
                    "score": _integer(row, "review_score"),
                    "title": _value(row, "review_comment_title"),
                    "message": _value(row, "review_comment_message"),
                    "created_at": _datetime(row, "review_creation_date"),
                    "answered_at": _datetime(row, "review_answer_timestamp"),
                }
                for row in _rows(root / "olist_order_reviews_dataset.csv")
            ),
        )
        db.session.add(
            DatasetImport(
                company_id=company_id,
                dataset_name="Brazilian E-Commerce Public Dataset by Olist",
                source_url=OLIST_SOURCE_URL,
                dataset_type="olist",
                is_synthetic=False,
                records_imported=sum(counts.values()),
            )
        )
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise
    return counts


def _order_row(row, customer_ids, company_id):
    purchase_timestamp = _datetime(row, "order_purchase_timestamp")
    return {
        "company_id": company_id,
        "external_id": _tenant_external_id(company_id, _value(row, "order_id")),
        "customer_id": _require_parent(
            customer_ids, _tenant_external_id(company_id, _value(row, "customer_id")), "order customer"
        ),
        "order_date": purchase_timestamp.date() if purchase_timestamp else None,
        "status": _value(row, "order_status"),
        "purchase_timestamp": purchase_timestamp,
        "approved_at": _datetime(row, "order_approved_at"),
        "shipped_at": _datetime(row, "order_delivered_carrier_date"),
        "delivered_at": _datetime(row, "order_delivered_customer_date"),
        "estimated_delivery_at": _datetime(row, "order_estimated_delivery_date"),
    }


def _item_row(row, order_ids, product_ids, seller_ids, company_id):
    product_external_id = _value(row, "product_id")
    seller_external_id = _value(row, "seller_id")
    return {
        "company_id": company_id,
        "order_id": _require_parent(
            order_ids, _tenant_external_id(company_id, _value(row, "order_id")), "order item"
        ),
        "product_id": (
            _require_parent(
                product_ids, _tenant_external_id(company_id, product_external_id), "order item product"
            )
            if product_external_id
            else None
        ),
        "seller_id": (
            _require_parent(
                seller_ids, _tenant_external_id(company_id, seller_external_id), "order item seller"
            )
            if seller_external_id
            else None
        ),
        "item_number": _integer(row, "order_item_id"),
        "qty": 1,
        "price": _number(row, "price"),
        "freight_value": _number(row, "freight_value"),
    }
