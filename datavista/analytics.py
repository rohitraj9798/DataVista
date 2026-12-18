"""Database-backed analytics for normalized CSV transaction datasets."""

import pandas as pd
from sqlalchemy import String, cast, func, literal, select

from .extensions import db
from .financials import has_complete_profit_inputs
from .models import (
    Customer,
    DatasetImport,
    ImportedSale,
    Order,
    OrderItem,
    Payment,
    Product,
)

_CANCELED_STATUSES = {"canceled", "cancelled"}
_RETURNED_STATUSES = {"returned", "refunded", "refund"}


def _sales_frame(dataset_import_id, start=None, end=None):
    query = ImportedSale.query.filter_by(dataset_import_id=dataset_import_id)
    if start is not None:
        query = query.filter(ImportedSale.order_date >= start)
    if end is not None:
        query = query.filter(ImportedSale.order_date <= end)
    rows = query.order_by(ImportedSale.source_row).all()
    if not rows:
        return pd.DataFrame()
    return pd.DataFrame(
        [
            {
                "order_key": row.order_key,
                "customer_key": row.customer_key,
                "order_date": row.order_date,
                "product_key": row.product_key,
                "product_name": row.product_name,
                "category": row.category or "Uncategorized",
                "region": row.region or "Unspecified",
                "status": row.status,
                "quantity": row.quantity,
                "unit_price": row.unit_price,
                "unit_cost": row.unit_cost,
                "discount_amount": row.discount_amount,
                "revenue": row.revenue,
                "profit": row.profit,
                "order_month": row.order_month,
                "order_year": row.order_year,
            }
            for row in rows
        ]
    )
    frame["net_sales"] = frame["revenue"] - frame["discount_amount"]
    frame.loc[frame["discount_amount"].isna(), "net_sales"] = pd.NA


def _valid_sales(frame):
    status = frame["status"].fillna("").str.strip().str.lower()
    return frame.loc[
        ~status.isin(_CANCELED_STATUSES | _RETURNED_STATUSES)
    ].copy()


def _round(value, digits=2):
    return round(float(value), digits)


def csv_dashboard_overview(dataset_import_id, start, end):
    """Return dashboard metrics in the same response shape as the Olist endpoint."""
    frame = _sales_frame(dataset_import_id, start, end)
    if frame.empty:
        return {"empty": True}

    valid = _valid_sales(frame)
    if valid.empty:
        return {"empty": True}
    revenue = float(valid["revenue"].sum())
    order_totals = valid.groupby("order_key", as_index=False)["revenue"].sum()
    order_count = len(order_totals)
    costs_available = has_complete_profit_inputs(valid)
    profit = float(valid["profit"].sum()) if costs_available else None
    monthly = (
        valid.groupby("order_month", as_index=False)["revenue"]
        .sum()
        .sort_values("order_month")
    )
    monthly_profit = (
        valid.groupby("order_month", as_index=False)["profit"]
        .sum()
        .sort_values("order_month")
        if costs_available
        else None
    )
    category = valid.groupby("category")["revenue"].sum().sort_values(ascending=False)
    region = valid.groupby("region")["revenue"].sum().sort_values(ascending=False)
    products = (
        valid.groupby("product_name")["revenue"]
        .sum()
        .nlargest(10)
    )
    status = (
        frame.drop_duplicates("order_key")["status"]
        .fillna("unknown")
        .value_counts()
    )
    recent = (
        frame.groupby("order_key", as_index=False)
        .agg(order_date=("order_date", "min"), status=("status", "first"), revenue=("revenue", "sum"))
        .sort_values(["order_date", "order_key"], ascending=[False, False])
        .head(8)
    )
    customer_count = (
        int(valid.loc[valid["customer_key"].ne(""), "customer_key"].nunique())
    )
    return {
        "kpis": {
            "revenue": _round(revenue),
            "profit": _round(profit) if profit is not None else None,
            "orders": int(order_count),
            "customers": customer_count,
            "aov": _round(revenue / order_count) if order_count else None,
            "margin": (
                _round(profit / revenue * 100, 1)
                if profit is not None and revenue
                else None
            ),
        },
        "monthly": {
            "labels": monthly["order_month"].tolist(),
            "revenue": [_round(value) for value in monthly["revenue"]],
            "profit": (
                [_round(value) for value in monthly_profit["profit"]]
                if monthly_profit is not None
                else None
            ),
        },
        "category": {
            "labels": category.index.tolist(),
            "values": [_round(value) for value in category.tolist()],
        },
        "region": {
            "labels": region.index.tolist(),
            "values": [_round(value) for value in region.tolist()],
        },
        "top": {
            "labels": products.index.tolist(),
            "values": [_round(value) for value in products.tolist()],
        },
        "status": {
            "labels": status.index.tolist(),
            "values": [int(value) for value in status.tolist()],
        },
        "recent_orders": [
            {
                "id": row.order_key,
                "date": row.order_date.isoformat(),
                "status": row.status,
                "revenue": _round(row.revenue),
            }
            for row in recent.itertuples(index=False)
        ],
    }


def csv_dataset_analysis(dataset_import_id):
    """Compute EDA, sales, customer, product, and regional summaries."""
    dataset = db.session.get(DatasetImport, dataset_import_id)
    if dataset is None or dataset.dataset_type != "csv" or dataset.status != "completed":
        return None

    frame = _sales_frame(dataset_import_id)
    if frame.empty:
        return None
    valid = _valid_sales(frame)
    order_totals = valid.groupby("order_key", as_index=False)["revenue"].sum()
    revenue = float(valid["revenue"].sum())

    customer_sales = valid.loc[valid["customer_key"].ne("")]
    customer_orders = customer_sales.groupby("customer_key")["order_key"].nunique()
    repeat_customers = int(customer_orders.gt(1).sum())
    customer_count = int(customer_orders.size)

    top_customers = (
        customer_sales.groupby("customer_key")
        .agg(orders=("order_key", "nunique"), revenue=("revenue", "sum"))
        .sort_values(["revenue", "customer_key"], ascending=[False, True])
        .head(10)
    )
    top_products = (
        valid.groupby(["product_key", "product_name"])
        .agg(units=("quantity", "sum"), revenue=("revenue", "sum"))
        .sort_values(["revenue", "product_key"], ascending=[False, True])
        .head(10)
    )
    categories = (
        valid.groupby("category")["revenue"].sum().sort_values(ascending=False).head(10)
    )
    regions = (
        valid.groupby("region")["revenue"].sum().sort_values(ascending=False).head(10)
    )
    monthly = (
        valid.groupby("order_month")["revenue"].sum().sort_index().items()
    )
    yearly = (
        valid.groupby("order_year")["revenue"].sum().sort_index().items()
    )
    dates = valid["order_date"]
    costs_available = has_complete_profit_inputs(valid)
    profit = float(valid["profit"].sum()) if costs_available else None
    unit_prices = valid["unit_price"]

    return {
        "dataset": {
            "id": dataset.id,
            "name": dataset.dataset_name,
            "filename": dataset.original_filename,
            "rows": dataset.records_imported,
            "quality_score": dataset.quality_score,
            "imported_at": dataset.imported_at.isoformat(),
        },
        "sales": {
            "revenue": _round(revenue),
            "orders": int(order_totals["order_key"].nunique()),
            "average_order_value": (
                _round(revenue / len(order_totals)) if not order_totals.empty else None
            ),
            "units_sold": int(valid["quantity"].sum()),
            "profit": _round(profit) if profit is not None else None,
            "monthly_revenue": [
                {"month": str(month), "revenue": _round(value)}
                for month, value in monthly
            ],
            "yearly_revenue": [
                {"year": int(year), "revenue": _round(value)}
                for year, value in yearly
            ],
        },
        "customers": {
            "identified_customers": customer_count,
            "repeat_customers": repeat_customers,
            "repeat_customer_rate": (
                _round(repeat_customers / customer_count * 100, 1)
                if customer_count
                else None
            ),
            "top_customers": [
                {
                    "customer_id": str(index),
                    "orders": int(row.orders),
                    "revenue": _round(row.revenue),
                }
                for index, row in top_customers.iterrows()
            ],
        },
        "products": {
            "top_products": [
                {
                    "product_id": str(index[0]),
                    "product_name": str(index[1]),
                    "units": int(row.units),
                    "revenue": _round(row.revenue),
                }
                for index, row in top_products.iterrows()
            ],
            "category_revenue": [
                {"category": str(name), "revenue": _round(value)}
                for name, value in categories.items()
            ],
        },
        "regions": [
            {"region": str(name), "revenue": _round(value)}
            for name, value in regions.items()
        ],
        "exploratory": {
            "date_start": min(dates).isoformat(),
            "date_end": max(dates).isoformat(),
            "average_unit_price": _round(unit_prices.mean()),
            "median_unit_price": _round(unit_prices.median()),
            "average_order_value": (
                _round(revenue / len(order_totals)) if not order_totals.empty else None
            ),
            "status_counts": {
                str(name): int(value)
                for name, value in frame.drop_duplicates("order_key")["status"]
                .fillna("unknown")
                .value_counts()
                .items()
            },
            "quality_report": dataset.quality_report or {},
        },
    }


_FRAME_COLUMNS = (
    "source_order_id",
    "order_key",
    "customer_key",
    "order_date",
    "product_key",
    "product_name",
    "category",
    "region",
    "city",
    "state",
    "status",
    "payment_type",
    "quantity",
    "unit_price",
    "unit_cost",
    "discount_amount",
    "shipping_fee",
    "revenue",
    "net_sales",
    "profit",
)


def dataset_sales_frame(
    dataset_import_id,
    start=None,
    end=None,
    category=None,
    region=None,
    payment_type=None,
    max_rows=None,
):
    """Load selected real dataset rows from the normalized or CSV schema."""
    dataset = db.session.get(DatasetImport, dataset_import_id)
    if dataset is None or dataset.status != "completed" or dataset.is_synthetic:
        return None

    if dataset.dataset_type == "csv":
        query = db.session.query(
            ImportedSale.id.label("source_order_id"),
            ImportedSale.order_key.label("order_key"),
            ImportedSale.customer_key.label("customer_key"),
            ImportedSale.order_date.label("order_date"),
            ImportedSale.product_key.label("product_key"),
            ImportedSale.product_name.label("product_name"),
            func.coalesce(ImportedSale.category, "Uncategorized").label("category"),
            func.coalesce(
                ImportedSale.region, ImportedSale.state, "Unspecified"
            ).label("region"),
            ImportedSale.city.label("city"),
            ImportedSale.state.label("state"),
            ImportedSale.status.label("status"),
            ImportedSale.payment_type.label("payment_type"),
            ImportedSale.quantity.label("quantity"),
            ImportedSale.unit_price.label("unit_price"),
            ImportedSale.unit_cost.label("unit_cost"),
            ImportedSale.discount_amount.label("discount_amount"),
            ImportedSale.shipping_fee.label("shipping_fee"),
            ImportedSale.revenue.label("revenue"),
            ImportedSale.profit.label("profit"),
        ).filter(ImportedSale.dataset_import_id == dataset_import_id)
        if start is not None:
            query = query.filter(ImportedSale.order_date >= start)
        if end is not None:
            query = query.filter(ImportedSale.order_date <= end)
        if category:
            query = query.filter(
                func.coalesce(ImportedSale.category, "Uncategorized") == category
            )
        if region:
            query = query.filter(
                func.coalesce(ImportedSale.region, "Unspecified") == region
            )
        if payment_type:
            query = query.filter(ImportedSale.payment_type == payment_type)
    else:
        order_key = func.coalesce(Order.external_id, cast(Order.id, String))
        customer_key = func.coalesce(
            Customer.customer_unique_id,
            Customer.external_id,
            cast(Customer.id, String),
        )
        product_key = func.coalesce(Product.external_id, cast(Product.id, String))
        product_name = func.coalesce(Product.name, Product.external_id, "Unknown product")
        query = (
            db.session.query(
                Order.id.label("source_order_id"),
                order_key.label("order_key"),
                customer_key.label("customer_key"),
                Order.order_date.label("order_date"),
                product_key.label("product_key"),
                product_name.label("product_name"),
                func.coalesce(Product.category, "Uncategorized").label("category"),
                func.coalesce(Customer.region, Customer.state, "Unspecified").label("region"),
                Customer.city.label("city"),
                Customer.state.label("state"),
                Order.status.label("status"),
                literal(None).label("payment_type"),
                OrderItem.qty.label("quantity"),
                OrderItem.price.label("unit_price"),
                Product.est_cost.label("unit_cost"),
                literal(None).label("discount_amount"),
                OrderItem.freight_value.label("shipping_fee"),
                (OrderItem.qty * OrderItem.price).label("revenue"),
                (OrderItem.qty * (OrderItem.price - Product.est_cost)).label("profit"),
            )
            .join(OrderItem, OrderItem.order_id == Order.id)
            .join(Customer, Customer.id == Order.customer_id)
            .outerjoin(Product, Product.id == OrderItem.product_id)
        )
        if start is not None:
            query = query.filter(Order.order_date >= start)
        if end is not None:
            query = query.filter(Order.order_date <= end)
        if category:
            query = query.filter(
                func.coalesce(Product.category, "Uncategorized") == category
            )
        if region:
            query = query.filter(
                func.coalesce(Customer.region, Customer.state, "Unspecified") == region
            )
        if payment_type:
            matching_payment = select(Payment.id).where(
                Payment.order_id == Order.id,
                Payment.payment_type == payment_type,
            )
            query = query.filter(matching_payment.exists())

    if max_rows is not None:
        query = query.limit(max_rows + 1)
    records = [dict(row._mapping) for row in query.all()]
    frame = pd.DataFrame.from_records(records, columns=_FRAME_COLUMNS)
    if frame.empty:
        return frame
    if dataset.dataset_type == "olist":
        internal_prefix = f"{dataset.company_id}:"
        for column in ("order_key", "customer_key", "product_key"):
            frame[column] = frame[column].map(
                lambda value: (
                    value[len(internal_prefix) :]
                    if isinstance(value, str) and value.startswith(internal_prefix)
                    else value
                )
            )
    frame["quantity"] = pd.to_numeric(frame["quantity"], errors="coerce")
    frame["unit_price"] = pd.to_numeric(frame["unit_price"], errors="coerce")
    frame["unit_cost"] = pd.to_numeric(frame["unit_cost"], errors="coerce")
    frame["discount_amount"] = pd.to_numeric(
        frame["discount_amount"], errors="coerce"
    )
    frame["shipping_fee"] = pd.to_numeric(
        frame["shipping_fee"], errors="coerce"
    )
    frame["revenue"] = pd.to_numeric(frame["revenue"], errors="coerce")
    frame["net_sales"] = frame["revenue"] - frame["discount_amount"]
    frame["profit"] = frame["net_sales"] - frame["quantity"] * frame["unit_cost"]
    frame.loc[
        frame["unit_cost"].isna() | frame["discount_amount"].isna(), "profit"
    ] = pd.NA
    frame.loc[frame["discount_amount"].isna(), "net_sales"] = pd.NA
    frame["order_month"] = pd.to_datetime(frame["order_date"]).dt.strftime("%Y-%m")
    frame["order_year"] = pd.to_datetime(frame["order_date"]).dt.year
    return frame


def dataset_filter_options(dataset_import_id):
    """Return real filter choices available in one dataset."""
    dataset = db.session.get(DatasetImport, dataset_import_id)
    if dataset is None or dataset.status != "completed" or dataset.is_synthetic:
        return None
    if dataset.dataset_type == "csv":
        return {
            "categories": [
                value
                for (value,) in db.session.query(
                    func.coalesce(ImportedSale.category, "Uncategorized")
                )
                .filter(ImportedSale.dataset_import_id == dataset_import_id)
                .distinct()
                .order_by(func.coalesce(ImportedSale.category, "Uncategorized"))
                .all()
            ],
            "regions": [
                value
                for (value,) in db.session.query(
                    func.coalesce(ImportedSale.region, "Unspecified")
                )
                .filter(ImportedSale.dataset_import_id == dataset_import_id)
                .distinct()
                .order_by(func.coalesce(ImportedSale.region, "Unspecified"))
                .all()
            ],
            "payment_types": [
                value
                for (value,) in db.session.query(ImportedSale.payment_type)
                .filter(
                    ImportedSale.dataset_import_id == dataset_import_id,
                    ImportedSale.payment_type.isnot(None),
                )
                .distinct()
                .order_by(ImportedSale.payment_type)
                .all()
            ],
        }

    return {
        "categories": [
            value
            for (value,) in db.session.query(
                func.coalesce(Product.category, "Uncategorized")
            )
            .select_from(OrderItem)
            .outerjoin(Product, Product.id == OrderItem.product_id)
            .join(Order, Order.id == OrderItem.order_id)
            .distinct()
            .order_by(func.coalesce(Product.category, "Uncategorized"))
            .all()
        ],
        "regions": [
            value
            for (value,) in db.session.query(
                func.coalesce(Customer.region, Customer.state, "Unspecified")
            )
            .join(Order, Order.customer_id == Customer.id)
            .distinct()
            .order_by(
                func.coalesce(Customer.region, Customer.state, "Unspecified")
            )
            .all()
        ],
        "payment_types": [
            value
            for (value,) in db.session.query(Payment.payment_type)
            .filter(Payment.payment_type.isnot(None))
            .distinct()
            .order_by(Payment.payment_type)
            .all()
        ],
    }


def _payment_summary(dataset, frame, filters):
    if frame.empty:
        return []
    if dataset.dataset_type == "csv":
        payments = frame.dropna(subset=["payment_type"])
        if payments.empty:
            return []
        grouped = (
            payments.groupby("payment_type")["revenue"]
            .sum()
            .sort_values(ascending=False)
        )
        return [
            {"payment_type": str(name), "value": _round(value)}
            for name, value in grouped.items()
        ]

    order_ids = (
        select(Order.id)
        .join(OrderItem, OrderItem.order_id == Order.id)
        .join(Customer, Customer.id == Order.customer_id)
        .outerjoin(Product, Product.id == OrderItem.product_id)
        .where(
            func.lower(func.coalesce(Order.status, ""))
            .notin_(_CANCELED_STATUSES)
        )
    )
    if filters["start"] is not None:
        order_ids = order_ids.where(Order.order_date >= filters["start"])
    if filters["end"] is not None:
        order_ids = order_ids.where(Order.order_date <= filters["end"])
    if filters["category"]:
        order_ids = order_ids.where(
            func.coalesce(Product.category, "Uncategorized") == filters["category"]
        )
    if filters["region"]:
        order_ids = order_ids.where(
            func.coalesce(Customer.region, Customer.state, "Unspecified")
            == filters["region"]
        )
    if filters["payment_type"]:
        order_ids = order_ids.where(
            select(Payment.id)
            .where(
                Payment.order_id == Order.id,
                Payment.payment_type == filters["payment_type"],
            )
            .exists()
        )
    payment_query = (
        db.session.query(
            Payment.payment_type,
            func.sum(Payment.value).label("value"),
        )
        .filter(Payment.order_id.in_(order_ids))
    )
    if filters["payment_type"]:
        payment_query = payment_query.filter(
            Payment.payment_type == filters["payment_type"]
        )
    payment_rows = (
        payment_query.group_by(Payment.payment_type)
        .order_by(func.sum(Payment.value).desc())
        .all()
    )
    return [
        {"payment_type": name or "Unknown", "value": _round(value or 0)}
        for name, value in payment_rows
    ]


def analytics_dashboard_data(dataset_import_id, filters):
    """Compute every dashboard metric and chart series from filtered DB rows."""
    dataset = db.session.get(DatasetImport, dataset_import_id)
    frame = dataset_sales_frame(
        dataset_import_id,
        start=filters["start"],
        end=filters["end"],
        category=filters["category"],
        region=filters["region"],
        payment_type=filters["payment_type"],
    )
    if dataset is None or frame is None:
        return None
    filter_options = dataset_filter_options(dataset_import_id)
    if frame.empty:
        return {
            "empty": True,
            "dataset": {"id": dataset.id, "name": dataset.dataset_name},
            "filters": filter_options or {
                "categories": [],
                "regions": [],
                "payment_types": [],
            },
            "kpis": {},
            "monthly": [],
            "categories": [],
            "products": [],
            "customers": [],
            "customer_growth": [],
            "regions": [],
            "profit_by_category": [],
            "payments": [],
            "statuses": [],
            "orders": [],
            "profit_available": False,
        }

    sales = _valid_sales(frame)
    revenue = float(sales["revenue"].sum())
    order_totals = (
        sales.groupby("order_key", as_index=False)
        .agg(revenue=("revenue", "sum"), profit=("profit", "sum"))
    )
    orders_count = int(order_totals["order_key"].nunique())
    identified_customers = sales.loc[
        sales["customer_key"].notna() & sales["customer_key"].ne("")
    ]
    customer_count = int(identified_customers["customer_key"].nunique())
    costs_available = has_complete_profit_inputs(sales)
    profit = float(sales["profit"].sum()) if costs_available else None
    net_sales = (
        float(sales["net_sales"].sum())
        if not sales.empty and sales["net_sales"].notna().all()
        else None
    )
    order_value = revenue / orders_count if orders_count else None
    margin = (
        profit / net_sales * 100
        if profit is not None and net_sales is not None and net_sales
        else None
    )

    monthly = (
        sales.groupby("order_month", as_index=False)
        .agg(revenue=("revenue", "sum"), profit=("profit", "sum"))
        .sort_values("order_month")
    )
    categories = (
        sales.groupby("category", as_index=False)
        .agg(revenue=("revenue", "sum"), orders=("order_key", "nunique"))
        .sort_values(["revenue", "category"], ascending=[False, True])
    )
    products = (
        sales.groupby(["product_key", "product_name", "category"], as_index=False)
        .agg(
            revenue=("revenue", "sum"),
            units=("quantity", "sum"),
            profit=("profit", "sum"),
        )
        .sort_values(["revenue", "product_name"], ascending=[False, True])
        .head(20)
    )
    customer_table = (
        identified_customers.groupby("customer_key", as_index=False)
        .agg(orders=("order_key", "nunique"), revenue=("revenue", "sum"))
        .sort_values(["revenue", "customer_key"], ascending=[False, True])
        .head(20)
    )
    customer_order_counts = identified_customers.groupby("customer_key")[
        "order_key"
    ].nunique()
    repeat_customers = int(customer_order_counts.gt(1).sum())
    customer_growth = (
        identified_customers.groupby("order_month")["customer_key"]
        .nunique()
        .sort_index()
    )
    regions = (
        sales.groupby("region", as_index=False)
        .agg(
            revenue=("revenue", "sum"),
            orders=("order_key", "nunique"),
            customers=("customer_key", "nunique"),
        )
        .sort_values(["revenue", "region"], ascending=[False, True])
    )
    profit_by_category = (
        sales.groupby("category", as_index=False)["profit"]
        .sum()
        .sort_values(["profit", "category"], ascending=[False, True])
        if costs_available
        else pd.DataFrame(columns=["category", "profit"])
    )
    statuses = (
        frame.drop_duplicates("order_key")["status"]
        .fillna("unknown")
        .value_counts()
    )
    order_table = (
        frame.groupby("order_key", as_index=False)
        .agg(order_date=("order_date", "min"), status=("status", "first"), revenue=("revenue", "sum"))
        .sort_values(["order_date", "order_key"], ascending=[False, False])
        .head(100)
    )
    return {
        "empty": False,
        "dataset": {
            "id": dataset.id,
            "name": dataset.dataset_name,
            "currency": "BRL" if dataset.dataset_type == "olist" else None,
        },
        "filters": filter_options or {
            "categories": [],
            "regions": [],
            "payment_types": [],
        },
        "kpis": {
            "revenue": _round(revenue),
            "net_sales": _round(net_sales) if net_sales is not None else None,
            "profit": _round(profit) if profit is not None else None,
            "orders": orders_count,
            "customers": customer_count,
            "average_order_value": _round(order_value) if order_value is not None else None,
            "profit_margin": _round(margin, 1) if margin is not None else None,
        },
        "monthly": [
            {
                "month": row.order_month,
                "revenue": _round(row.revenue),
                "profit": _round(row.profit) if costs_available else None,
            }
            for row in monthly.itertuples(index=False)
        ],
        "categories": [
            {
                "category": row.category,
                "revenue": _round(row.revenue),
                "orders": int(row.orders),
            }
            for row in categories.itertuples(index=False)
        ],
        "products": [
            {
                "product_id": row.product_key,
                "product": row.product_name,
                "category": row.category,
                "units": int(row.units),
                "revenue": _round(row.revenue),
                "profit": _round(row.profit) if costs_available else None,
            }
            for row in products.itertuples(index=False)
        ],
        "customers": [
            {
                "customer": str(row.customer_key),
                "orders": int(row.orders),
                "revenue": _round(row.revenue),
            }
            for row in customer_table.itertuples(index=False)
        ],
        "customer_summary": {
            "identified": int(customer_order_counts.size),
            "repeat": repeat_customers,
            "repeat_rate_percent": (
                _round(repeat_customers / customer_order_counts.size * 100, 1)
                if customer_order_counts.size
                else None
            ),
        },
        "customer_growth": [
            {"month": str(month), "customers": int(count)}
            for month, count in customer_growth.items()
        ],
        "regions": [
            {
                "region": row.region,
                "revenue": _round(row.revenue),
                "orders": int(row.orders),
                "customers": int(row.customers),
            }
            for row in regions.itertuples(index=False)
        ],
        "profit_by_category": [
            {"category": row.category, "profit": _round(row.profit)}
            for row in profit_by_category.itertuples(index=False)
        ],
        "payments": _payment_summary(
            dataset,
            sales,
            filters,
        ),
        "statuses": [
            {"status": str(status), "orders": int(count)}
            for status, count in statuses.items()
        ],
        "orders": [
            {
                "order": row.order_key,
                "date": row.order_date.isoformat(),
                "status": row.status,
                "revenue": _round(row.revenue),
            }
            for row in order_table.itertuples(index=False)
        ],
        "profit_available": costs_available,
    }
