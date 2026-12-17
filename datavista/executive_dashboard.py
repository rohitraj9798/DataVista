"""Executive dashboard calculations over one selected, real dataset."""

from datetime import timedelta

import pandas as pd
from sqlalchemy import String, cast, func, literal

from .extensions import db
from .models import (
    Customer,
    DatasetImport,
    ImportedSale,
    Order,
    OrderItem,
    Payment,
    Product,
)

_CANCELLED = {"cancelled", "canceled", "cancel"}
_RETURNED = {"returned", "return", "refunded", "refund"}
_EXCLUDED = _CANCELLED | _RETURNED


def _status_kind(value):
    status = str(value or "").strip().lower().replace("-", " ").replace("_", " ")
    words = status.split()
    if status in _CANCELLED or any(word.startswith("cancel") for word in words):
        return "cancelled"
    if status in _RETURNED or any(
        word.startswith(("return", "refund")) for word in words
    ):
        return "returned"
    return "active"


def _load_sales(dataset, start, end):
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
        ).filter(
            ImportedSale.dataset_import_id == dataset.id,
            ImportedSale.order_date >= start,
            ImportedSale.order_date <= end,
        )
    else:
        order_key = func.coalesce(Order.external_id, cast(Order.id, String))
        customer_key = func.coalesce(
            Customer.customer_unique_id,
            Customer.external_id,
            cast(Customer.id, String),
        )
        product_key = func.coalesce(Product.external_id, cast(Product.id, String))
        query = (
            db.session.query(
                Order.id.label("source_order_id"),
                order_key.label("order_key"),
                customer_key.label("customer_key"),
                Order.order_date.label("order_date"),
                product_key.label("product_key"),
                func.coalesce(
                    Product.name, Product.external_id, "Unknown product"
                ).label("product_name"),
                func.coalesce(Product.category, "Uncategorized").label("category"),
                func.coalesce(
                    Customer.region, Customer.state, "Unspecified"
                ).label("region"),
                Customer.city.label("city"),
                Customer.state.label("state"),
                Order.status.label("status"),
                literal(None).label("payment_type"),
                OrderItem.qty.label("quantity"),
                OrderItem.price.label("unit_price"),
                Product.est_cost.label("unit_cost"),
                literal(None).label("discount_amount"),
                OrderItem.freight_value.label("shipping_fee"),
            )
            .join(OrderItem, OrderItem.order_id == Order.id)
            .join(Customer, Customer.id == Order.customer_id)
            .outerjoin(Product, Product.id == OrderItem.product_id)
            .filter(Order.order_date >= start, Order.order_date <= end)
        )

    frame = pd.DataFrame.from_records(
        [dict(row._mapping) for row in query.all()]
    )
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

    for column in (
        "quantity",
        "unit_price",
        "unit_cost",
        "discount_amount",
        "shipping_fee",
    ):
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
    frame["order_date"] = pd.to_datetime(frame["order_date"], errors="coerce")
    frame["status_kind"] = frame["status"].map(_status_kind)
    frame["gross_sales"] = frame["quantity"] * frame["unit_price"]
    return frame


def _finance(frame):
    if frame.empty:
        return {
            "gross_sales": 0.0,
            "net_sales": 0.0,
            "discount": None,
            "discount_status": "not_provided",
            "cogs": None,
            "profit": None,
            "costs_available": False,
            "profit_available": False,
            "revenue_basis": "gross_sales",
        }

    gross_sales = float(frame["gross_sales"].sum())
    discounts = frame["discount_amount"]
    recorded_discounts = int(discounts.notna().sum())
    if recorded_discounts == 0:
        discount = None
        net_sales = None
        discount_status = "not_provided"
    elif recorded_discounts == len(frame):
        discount = float(discounts.sum())
        net_sales = gross_sales - discount
        discount_status = "recorded"
    else:
        discount = None
        net_sales = None
        discount_status = "incomplete"

    costs_available = bool(not frame.empty and frame["unit_cost"].notna().all())
    profit_available = costs_available and net_sales is not None
    cogs = (
        float((frame["quantity"] * frame["unit_cost"]).sum())
        if costs_available
        else None
    )
    profit = net_sales - cogs if profit_available else None
    revenue_basis = (
        "net_sales"
        if discount_status == "recorded"
        else "gross_sales"
    )
    return {
        "gross_sales": gross_sales,
        "net_sales": net_sales,
        "discount": discount,
        "discount_status": discount_status,
        "cogs": cogs,
        "profit": profit,
        "costs_available": costs_available,
        "profit_available": profit_available,
        "revenue_basis": revenue_basis,
    }


def _growth(current, previous):
    if current is None or previous is None or previous == 0:
        return None
    return round((current - previous) / abs(previous) * 100, 1)


def _grouped_values(frame, column, value_column="revenue"):
    populated = frame[column].notna() & frame[column].astype(str).str.strip().ne("")
    if not populated.any():
        return []
    values = frame.loc[populated].groupby(column)[value_column].sum()
    return [
        {"name": str(name or "Unspecified"), "value": round(float(value), 2)}
        for name, value in values.sort_values(ascending=False).items()
    ]


def _period_key(dates, granularity):
    if granularity == "daily":
        return dates.dt.strftime("%Y-%m-%d")
    if granularity == "weekly":
        return dates.dt.to_period("W-SUN").map(
            lambda period: period.start_time.strftime("%Y-%m-%d")
        )
    return dates.dt.strftime("%Y-%m")


def executive_dashboard_overview(dataset_id, start, end, granularity="monthly"):
    """Return dashboard KPIs, chart series, and tables from database records."""
    dataset = db.session.get(DatasetImport, dataset_id)
    if dataset is None or dataset.status != "completed" or dataset.is_synthetic:
        return None
    if granularity not in {"daily", "weekly", "monthly"}:
        raise ValueError("Granularity must be daily, weekly, or monthly.")

    frame = _load_sales(dataset, start, end)
    if frame.empty:
        return {"empty": True}

    all_orders = frame.drop_duplicates("order_key")
    realized = frame.loc[~frame["status_kind"].isin(_EXCLUDED)].copy()
    if realized.empty:
        return {"empty": True}

    finance = _finance(realized)
    revenue = (
        finance["net_sales"]
        if finance["net_sales"] is not None
        else finance["gross_sales"]
    )
    realized["revenue"] = realized["gross_sales"]
    if finance["discount_status"] == "recorded":
        realized["revenue"] = (
            realized["gross_sales"] - realized["discount_amount"]
        )
    elif finance["discount_status"] == "incomplete":
        realized["revenue"] = realized["gross_sales"]

    if finance["profit_available"]:
        discount_values = (
            realized["discount_amount"].fillna(0)
            if finance["discount_status"] == "recorded"
            else 0
        )
        realized["row_profit"] = (
            realized["gross_sales"]
            - discount_values
            - realized["quantity"] * realized["unit_cost"]
        )

    order_totals = (
        realized.groupby("order_key", as_index=False)
        .agg(
            revenue=("revenue", "sum"),
            order_date=("order_date", "min"),
            profit=(
                "row_profit",
                "sum",
            ) if finance["profit_available"] else ("revenue", "sum"),
            customer_key=("customer_key", "first"),
        )
    )
    realized_orders = int(order_totals["order_key"].nunique())
    customers = int(
        realized.loc[
            realized["customer_key"].notna()
            & realized["customer_key"].astype(str).str.strip().ne(""),
            "customer_key",
        ].nunique()
    )
    negative_orders = (
        order_totals.loc[order_totals["profit"] < 0]
        if finance["profit_available"]
        else pd.DataFrame()
    )
    loss_total = (
        float((-negative_orders["profit"]).sum())
        if finance["profit_available"]
        else None
    )

    realized["_period"] = _period_key(realized["order_date"], granularity)
    trend = realized.groupby("_period", as_index=False).agg(
        revenue=("revenue", "sum")
    )
    if finance["profit_available"]:
        profit_by_period = realized.groupby("_period")["row_profit"].sum()
        trend["profit"] = trend["_period"].map(profit_by_period)
        period_orders = order_totals.copy()
        period_orders["_period"] = _period_key(period_orders["order_date"], granularity)
        period_loss = (
            period_orders.assign(loss=period_orders["profit"].clip(upper=0).abs())
            .groupby("_period")["loss"]
            .sum()
        )
        trend["loss"] = trend["_period"].map(period_loss).fillna(0)

    products = (
        realized.groupby(
            ["product_key", "product_name", "category"], as_index=False
        )
        .agg(units=("quantity", "sum"), revenue=("revenue", "sum"))
        .sort_values(["revenue", "product_name"], ascending=[False, True])
        .head(10)
    )
    if finance["profit_available"]:
        product_profit = (
            realized.groupby(
                ["product_key", "product_name", "category"], as_index=False
            )["row_profit"]
            .sum()
        )
        products = products.merge(
            product_profit,
            on=["product_key", "product_name", "category"],
            how="left",
        )

    category_values = _grouped_values(realized, "category")
    region_values = _grouped_values(realized, "region")
    city_values = _grouped_values(realized, "city")
    state_values = _grouped_values(realized, "state")
    if dataset.dataset_type == "csv":
        payment_values = _grouped_values(
            realized.dropna(subset=["payment_type"]), "payment_type"
        )
        payment_basis = "Recorded transaction sales by uploaded payment method."
    else:
        order_ids = realized["source_order_id"].dropna().unique().tolist()
        payment_rows = (
            db.session.query(
                Payment.payment_type,
                func.sum(Payment.value).label("value"),
            )
            .filter(Payment.order_id.in_(order_ids))
            .group_by(Payment.payment_type)
            .order_by(func.sum(Payment.value).desc())
            .all()
            if order_ids
            else []
        )
        payment_values = [
            {"name": str(name or "Unspecified"), "value": round(float(value or 0), 2)}
            for name, value in payment_rows
        ]
        payment_basis = (
            "Recorded payment values may include the separately reported freight fee."
        )

    status_counts = (
        all_orders["status_kind"].value_counts().to_dict()
    )
    cancelled_orders = int(status_counts.get("cancelled", 0))
    returned_orders = int(status_counts.get("returned", 0))
    total_orders = int(all_orders["order_key"].nunique())
    shipping = realized["shipping_fee"]
    shipping_available = bool(shipping.notna().any())
    shipping_fee = float(shipping.sum()) if shipping_available else None

    start_date = pd.Timestamp(start).date()
    end_date = pd.Timestamp(end).date()
    period_days = (end_date - start_date).days + 1
    previous_start = start_date - timedelta(days=period_days)
    previous_end = start_date - timedelta(days=1)
    previous = _load_sales(dataset, previous_start, previous_end)
    previous_active = previous.loc[
        ~previous["status_kind"].isin(_EXCLUDED)
    ] if not previous.empty else previous
    current_customer_keys = realized.loc[
        realized["customer_key"].notna()
        & realized["customer_key"].astype(str).str.strip().ne(""),
        "customer_key",
    ]
    current_customers = set(current_customer_keys.astype(str))
    previous_customers = (
        set(
            previous_active.loc[
                previous_active["customer_key"].notna()
                & previous_active["customer_key"].astype(str).str.strip().ne(""),
                "customer_key",
            ].astype(str)
        )
        if not previous_active.empty
        else set()
    )
    previous_finance = _finance(previous_active)
    previous_revenue = (
        previous_finance["net_sales"]
        if previous_finance["net_sales"] is not None
        else previous_finance["gross_sales"]
    )
    current_retained = len(current_customers & previous_customers)
    retention = (
        current_retained / len(previous_customers) * 100
        if previous_customers
        else None
    )
    current_profit = finance["profit"]
    previous_profit = previous_finance["profit"]

    recent = (
        frame.groupby("order_key", as_index=False)
        .agg(
            order_date=("order_date", "min"),
            status=("status", "first"),
            status_kind=("status_kind", "first"),
            revenue=("gross_sales", "sum"),
        )
        .sort_values(["order_date", "order_key"], ascending=[False, False])
        .head(10)
    )
    monthly_sales = realized.assign(
        _month=realized["order_date"].dt.strftime("%Y-%m")
    ).groupby("_month", as_index=False).agg(revenue=("revenue", "sum"))
    if finance["profit_available"]:
        monthly_profit = realized.assign(
            _month=realized["order_date"].dt.strftime("%Y-%m")
        ).groupby("_month")["row_profit"].sum()
        monthly_sales["profit"] = monthly_sales["_month"].map(monthly_profit)
    status_sales = (
        all_orders["status"].fillna("unknown").value_counts().rename_axis("name")
    )
    profit_margin = (
        finance["profit"] / finance["net_sales"] * 100
        if finance["profit"] is not None and finance["net_sales"]
        else None
    )

    notes = []
    if finance["discount_status"] == "not_provided":
        notes.append(
            "No separate discount field was uploaded; revenue uses recorded unit price × quantity."
        )
    elif finance["discount_status"] == "incomplete":
        notes.append(
            "Discount values are incomplete; net sales and profit are unavailable. Revenue shows gross sales."
        )
    if not finance["costs_available"]:
        notes.append(
            "Cost data unavailable: provide unit_cost for every eligible sales row to calculate COGS, estimated profit, and loss."
        )
    elif not finance["profit_available"]:
        notes.append(
            "Discount data unavailable: provide a discount amount for every eligible row to calculate net sales and estimated profit."
        )
    if not shipping_available:
        notes.append("Shipping fees were not present in the selected dataset.")
    else:
        notes.append(
            "Shipping fees are reported separately and are not added to revenue or deducted from profit."
        )

    return {
        "empty": False,
        "dataset": {
            "id": dataset.id,
            "name": dataset.dataset_name,
            "type": dataset.dataset_type,
        },
        "currency": "INR" if dataset.dataset_type == "csv" else "BRL",
        "granularity": granularity,
        "accounting": {
            "revenue_basis": finance["revenue_basis"],
            "discount_status": finance["discount_status"],
            "discount": round(finance["discount"], 2)
            if finance["discount"] is not None
            else None,
            "gross_sales": round(finance["gross_sales"], 2),
            "net_sales": round(finance["net_sales"], 2)
            if finance["net_sales"] is not None
            else None,
            "cogs": round(finance["cogs"], 2)
            if finance["cogs"] is not None
            else None,
            "shipping_fee": round(shipping_fee, 2)
            if shipping_fee is not None
            else None,
            "costs_available": finance["costs_available"],
            "profit_available": finance["profit_available"],
            "profit_label": "Estimated Profit",
            "notes": notes,
        },
        "kpis": {
            "revenue": round(float(revenue), 2),
            "gross_sales": round(finance["gross_sales"], 2),
            "net_sales": round(finance["net_sales"], 2)
            if finance["net_sales"] is not None
            else None,
            "profit": round(finance["profit"], 2)
            if finance["profit"] is not None
            else None,
            "loss": round(loss_total, 2) if loss_total is not None else None,
            "loss_orders": int(len(negative_orders))
            if finance["profit_available"]
            else None,
            "orders": total_orders,
            "realized_orders": realized_orders,
            "customers": customers,
            "aov": round(float(revenue) / realized_orders, 2)
            if realized_orders
            else None,
            "margin": round(profit_margin, 1)
            if profit_margin is not None
            else None,
            "cancelled_orders": cancelled_orders,
            "returned_orders": returned_orders,
            "cancelled_returned_orders": cancelled_orders + returned_orders,
            "cancellation_rate": round(
                cancelled_orders / total_orders * 100, 1
            )
            if total_orders
            else None,
            "shipping_fee": round(shipping_fee, 2)
            if shipping_fee is not None
            else None,
        },
        "trend": {
            "labels": trend["_period"].astype(str).tolist(),
            "revenue": [round(float(value), 2) for value in trend["revenue"]],
            "profit": (
                [round(float(value), 2) for value in trend["profit"]]
                if finance["profit_available"]
                else None
            ),
            "loss": (
                [round(float(value), 2) for value in trend["loss"]]
                if finance["profit_available"]
                else None
            ),
        },
        "monthly": {
            "labels": monthly_sales["_month"].astype(str).tolist(),
            "revenue": [
                round(float(value), 2) for value in monthly_sales["revenue"]
            ],
            "profit": (
                [round(float(value), 2) for value in monthly_sales["profit"]]
                if finance["profit_available"]
                else None
            ),
        },
        "category": {
            "labels": [item["name"] for item in category_values],
            "values": [item["value"] for item in category_values],
        },
        "region": {
            "labels": [item["name"] for item in region_values],
            "values": [item["value"] for item in region_values],
        },
        "top": {
            "labels": products["product_name"].astype(str).tolist(),
            "values": [round(float(value), 2) for value in products["revenue"]],
        },
        "status": {
            "labels": status_sales.index.astype(str).tolist(),
            "values": [int(value) for value in status_sales.values],
        },
        "breakdowns": {
            "category": category_values,
            "region": region_values,
            "city": city_values,
            "state": state_values,
        },
        "category": category_values,
        "payment": {"values": payment_values, "basis": payment_basis},
        "region": region_values,
        "city": city_values,
        "state": state_values,
        "products": [
            {
                "name": str(row.product_name),
                "category": str(row.category),
                "units": int(row.units),
                "revenue": round(float(row.revenue), 2),
                "profit": round(float(row.row_profit), 2)
                if finance["profit_available"]
                else None,
                "margin": round(float(row.row_profit / row.revenue * 100), 1)
                if finance["profit_available"] and row.revenue
                else None,
            }
            for row in products.itertuples(index=False)
        ],
        "statuses": [
            {"name": str(name), "value": int(value)}
            for name, value in status_counts.items()
        ],
        "recent_orders": [
            {
                "id": str(row.order_key),
                "date": row.order_date.date().isoformat()
                if pd.notna(row.order_date)
                else "",
                "status": str(row.status or "Unknown"),
                "status_kind": str(row.status_kind),
                "revenue": round(float(row.revenue), 2),
            }
            for row in recent.itertuples(index=False)
        ],
        "performance": {
            "revenue_growth": _growth(float(revenue), previous_revenue),
            "profit_growth": _growth(current_profit, previous_profit),
            "cancellation_rate": round(
                cancelled_orders / total_orders * 100, 1
            )
            if total_orders
            else None,
            "customer_retention": round(retention, 1)
            if retention is not None
            else None,
            "retained_customers": current_retained,
            "previous_period_customers": len(previous_customers),
            "retention_basis": (
                "Share of customers from the immediately preceding equal-length period who also purchased in this range."
            ),
        },
    }
