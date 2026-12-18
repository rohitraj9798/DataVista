import csv
import io
import math
import re
import zipfile
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import pytest
from openpyxl import Workbook
from sqlalchemy import text
from werkzeug.security import generate_password_hash

from datavista import create_app
from datavista import data_processing
from datavista.data_processing import CSVValidationError, prepare_csv, prepare_upload
from datavista.executive_dashboard import _finance
from datavista.extensions import db
from datavista.models import (
    Customer,
    DatasetImport,
    ImportedSale,
    Order,
    OrderItem,
    Payment,
    Product,
    Seller,
    User,
)
from docs import routes as web_routes


@pytest.fixture
def app():
    return create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "phase-four-test-secret",
            "SQLALCHEMY_DATABASE_URI": "sqlite://",
            "AUTO_INIT_DB": True,
            "SEED_DEMO_DATA": False,
            "WTF_CSRF_ENABLED": True,
        }
    )


def _csv_bytes():
    rows = [
        ["o1", "2024-01-05", "c1", "p1", "Book A", "Books", "North", "delivered", "credit_card", "2", "10", "4"],
        ["o1", "2024-01-05", "c1", "p1", "Book A", "Books", "North", "delivered", "credit_card", "2", "10", "4"],
        ["o2", "2024-02-05", "c1", "p2", "Book B", "Books", "North", "delivered", "debit_card", "1", "20", "6"],
        ["o3", "2024-03-05", "c2", "p3", "Lamp C", "Home", "South", "delivered", "credit_card", "1", "30", "10"],
        ["o4", "2024-04-05", "c2", "p4", "Lamp D", "Home", "South", "delivered", "debit_card", "1", "40", "20"],
        ["o5", "2024-05-05", "c3", "p5", "Device E", "Tech", "East", "delivered", "credit_card", "1", "1000", "500"],
        ["o6", "not-a-date", "c3", "p6", "Device F", "Tech", "East", "delivered", "credit_card", "1", "500", "250"],
        ["o7", "2024-06-05", "c3", "p7", "Device G", "Tech", "East", "canceled", "pix", "1", "500", "250"],
    ]
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(
        [
            "order_id",
            "date",
            "customer_id",
            "product_id",
            "product_name",
            "category",
            "region",
            "status",
            "payment_type",
            "qty",
            "price",
            "unit_cost",
        ]
    )
    writer.writerows(rows)
    return output.getvalue().encode()


def _authenticated_client(app):
    with app.app_context():
        user = User(
            name="Analyst",
            email="phase-four@example.com",
            password_hash=generate_password_hash("test-password"),
            role="data_analyst",
        )
        db.session.add(user)
        db.session.commit()
        user_id = user.id

    client = app.test_client()
    with client.session_transaction() as session:
        session["uid"] = user_id
    return client


def _csrf_header(client):
    response = client.get("/data-import")
    assert response.status_code == 200
    token = re.search(rb'<meta name="csrf-token" content="([^"]+)"', response.data)
    assert token is not None
    return {"X-CSRFToken": token.group(1).decode()}


def _upload(client, path, filename="sales.csv", content=None, headers=None):
    return client.post(
        path,
        data={"file": (io.BytesIO(content or _csv_bytes()), filename)},
        headers=headers,
        content_type="multipart/form-data",
    )


def _sized_valid_csv(size):
    header = b"order_id,order_date,product_name,quantity,unit_price,padding\n"
    prefix = b"order-1,2024-01-01,Product,1,10,"
    padding = size - len(header) - len(prefix) - 1
    if padding < 1:
        raise ValueError("Requested CSV size is too small.")
    return header + prefix + b"x" * padding + b"\n"


def _financial_sample_csv(order_count=300):
    products = (
        ("sku-a", "Product A", 100, 35),
        ("sku-b", "Product B", 80, 55),
        ("sku-c", "Product C", 40, 15),
        ("sku-d", "Loss-making product", 50, 70),
    )
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(
        [
            "order_id",
            "order_date",
            "customer_id",
            "product_id",
            "product_name",
            "status",
            "quantity",
            "unit_price",
            "Cost per unit",
            "Discount value",
            "shipping_fee",
        ]
    )
    expected = {
        "orders": order_count,
        "realized_orders": 0,
        "cancelled_orders": 0,
        "returned_orders": 0,
        "gross_sales": 0,
        "discount": 0,
        "net_sales": 0,
        "cogs": 0,
        "profit": 0,
        "loss": 0,
        "loss_orders": 0,
        "shipping_fee": 0,
        "monthly": {},
        "products": {},
    }

    for index in range(order_count):
        product_id, product_name, unit_price, unit_cost = products[index % len(products)]
        quantity = 1 + (index // len(products)) % 4
        discount = 10 if index % 2 == 0 else 0
        status = (
            "cancelled"
            if index % 15 == 0
            else "returned"
            if index % 15 == 1
            else "delivered"
        )
        order_date = date(2024, 1, 1) + timedelta(days=index)
        gross = quantity * unit_price
        net = gross - discount
        cogs = quantity * unit_cost
        profit = net - cogs
        writer.writerow(
            [
                f"order-{index:03d}",
                order_date.isoformat(),
                f"customer-{index % 25:02d}",
                product_id,
                product_name,
                status,
                quantity,
                unit_price,
                unit_cost,
                discount,
                7,
            ]
        )
        if status == "cancelled":
            expected["cancelled_orders"] += 1
        elif status == "returned":
            expected["returned_orders"] += 1
        else:
            expected["realized_orders"] += 1
            expected["gross_sales"] += gross
            expected["discount"] += discount
            expected["net_sales"] += net
            expected["cogs"] += cogs
            expected["profit"] += profit
            expected["shipping_fee"] += 7
            month = order_date.strftime("%Y-%m")
            month_values = expected["monthly"].setdefault(
                month, {"gross_sales": 0, "net_sales": 0, "profit": 0}
            )
            month_values["gross_sales"] += gross
            month_values["net_sales"] += net
            month_values["profit"] += profit
            product_values = expected["products"].setdefault(
                product_name, {"gross_sales": 0, "profit": 0}
            )
            product_values["gross_sales"] += gross
            product_values["profit"] += profit
            if profit < 0:
                expected["loss"] -= profit
                expected["loss_orders"] += 1

    return output.getvalue().encode(), expected


def test_finance_unit_summary_withholds_incomplete_values():
    rows = pd.DataFrame(
        {
            "gross_sales": [200.0, 50.0],
            "quantity": [2, 1],
            "unit_cost": [60.0, 30.0],
            "discount_amount": [10.0, 0.0],
        }
    )

    complete = _finance(rows)
    assert complete["gross_sales"] == 250
    assert complete["discount"] == 10
    assert complete["net_sales"] == 240
    assert complete["cogs"] == 150
    assert complete["profit"] == 90
    assert complete["costs_available"] is True
    assert complete["profit_available"] is True

    missing_cost = rows.copy()
    missing_cost.loc[1, "unit_cost"] = float("nan")
    incomplete_costs = _finance(missing_cost)
    assert incomplete_costs["net_sales"] == 240
    assert incomplete_costs["cogs"] is None
    assert incomplete_costs["profit"] is None
    assert incomplete_costs["costs_available"] is False
    assert incomplete_costs["profit_available"] is False

    missing_discount = rows.copy()
    missing_discount.loc[1, "discount_amount"] = float("nan")
    incomplete_discounts = _finance(missing_discount)
    assert incomplete_discounts["discount"] is None
    assert incomplete_discounts["net_sales"] is None
    assert incomplete_discounts["cogs"] == 150
    assert incomplete_discounts["profit"] is None
    assert incomplete_discounts["discount_status"] == "incomplete"


def test_csv_cleaning_profiles_duplicates_outliers_and_features():
    prepared = prepare_csv(_csv_bytes(), "sales.csv")

    assert len(prepared.frame) == 6
    assert prepared.quality_report["rows_received"] == 8
    assert prepared.quality_report["invalid_rows_removed"] == 1
    assert prepared.quality_report["duplicate_rows_removed"] == 1
    assert prepared.quality_report["outliers_detected"]["unit_price"] == 1
    assert prepared.quality_score == 75.0
    first = prepared.frame.iloc[0]
    assert first.order_date.isoformat() == "2024-01-05"
    assert first.order_month == "2024-01"
    assert first.order_year == 2024
    assert first.revenue == 20
    assert math.isnan(first.profit)


def test_executive_overview_applies_accounting_and_excludes_cancelled_returns(app):
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(
        [
            "order_id", "date", "customer_id", "product_id", "product_name",
            "category", "region", "city", "state", "status", "payment_type",
            "qty", "price", "unit_cost", "discount_amount", "shipping_fee",
        ]
    )
    writer.writerows(
        [
            ["o1", "2024-01-02", "c1", "p1", "Book", "Books", "West", "Mumbai", "MH", "delivered", "UPI", 2, 50, 20, 5, 4],
            ["o2", "2024-01-03", "c1", "p2", "Loss item", "Home", "West", "Pune", "MH", "shipped", "Cash", 1, 10, 20, 0, 1],
            ["o3", "2024-01-04", "c2", "p3", "Cancelled", "Home", "East", "Kolkata", "WB", "cancelled", "UPI", 1, 900, 100, 0, 8],
            ["o4", "2024-01-05", "c3", "p4", "Returned", "Tech", "South", "Chennai", "TN", "returned", "Card", 1, 700, 100, 0, 10],
        ]
    )
    client = _authenticated_client(app)
    imported = _upload(
        client,
        "/api/datasets/import",
        content=output.getvalue().encode(),
        headers=_csrf_header(client),
    )
    assert imported.status_code == 201
    dataset_id = imported.get_json()["import_id"]

    response = client.get(
        f"/api/overview?dataset_id={dataset_id}&start=2024-01-01"
        "&end=2024-01-31&granularity=daily"
    )
    assert response.status_code == 200
    data = response.get_json()

    assert data["kpis"]["gross_sales"] == 110
    assert data["kpis"]["net_sales"] == 105
    assert data["kpis"]["revenue"] == 105
    assert data["accounting"]["discount"] == 5
    assert data["accounting"]["cogs"] == 60
    assert data["accounting"]["shipping_fee"] == 5
    assert data["kpis"]["profit"] == 45
    assert data["kpis"]["loss"] == 10
    assert data["kpis"]["loss_orders"] == 1
    assert data["kpis"]["margin"] == 42.9
    assert data["kpis"]["orders"] == 4
    assert data["kpis"]["realized_orders"] == 2
    assert data["kpis"]["cancelled_orders"] == 1
    assert data["kpis"]["returned_orders"] == 1
    assert data["kpis"]["cancelled_returned_orders"] == 2
    assert data["kpis"]["cancellation_rate"] == 25.0
    assert data["trend"]["labels"] == ["2024-01-02", "2024-01-03"]
    assert data["trend"]["profit"] == [55, -10]
    assert data["trend"]["loss"] == [0, 10]
    assert data["city"][0] == {"name": "Mumbai", "value": 95}
    assert data["state"][0] == {"name": "MH", "value": 105}
    assert data["payment"]["values"][0] == {"name": "UPI", "value": 95}


def test_executive_overview_reports_missing_cost_and_discount_inputs(app):
    client = _authenticated_client(app)
    rows = list(csv.reader(io.StringIO(_csv_bytes().decode())))
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(rows[0][:-1])
    writer.writerows(row[:-1] for row in rows[1:])
    imported = _upload(
        client,
        "/api/datasets/import",
        content=output.getvalue().encode(),
        headers=_csrf_header(client),
    )
    dataset_id = imported.get_json()["import_id"]
    response = client.get(
        f"/api/overview?dataset_id={dataset_id}&start=2024-01-01"
        "&end=2024-12-31"
    )

    assert response.status_code == 200
    data = response.get_json()
    assert data["accounting"]["costs_available"] is False
    assert data["accounting"]["discount_status"] == "not_provided"
    assert data["accounting"]["discount"] is None
    assert data["kpis"]["revenue"] == 1110
    assert data["kpis"]["profit"] is None
    assert data["kpis"]["loss"] is None
    assert data["kpis"]["margin"] is None
    assert any("Cost data unavailable" in note for note in data["accounting"]["notes"])


def test_300_order_financial_pipeline_matches_database_and_analytics(app):
    client = _authenticated_client(app)
    content, expected = _financial_sample_csv()
    imported = _upload(
        client,
        "/api/datasets/import",
        filename="financial-sample.csv",
        content=content,
        headers=_csrf_header(client),
    )
    assert imported.status_code == 201
    import_data = imported.get_json()
    dataset_id = import_data["import_id"]
    assert import_data["records_imported"] == 300

    with app.app_context():
        stored_count = ImportedSale.query.filter_by(
            dataset_import_id=dataset_id
        ).count()
        assert stored_count == 300
        assert (
            ImportedSale.query.filter_by(
                dataset_import_id=dataset_id,
                product_key="sku-a",
            )
            .order_by(ImportedSale.source_row)
            .first()
            .unit_cost
            == 35
        )
        database_totals = db.session.execute(
            text(
                """
                SELECT COUNT(*) AS row_count,
                       SUM(quantity * unit_price) AS gross_sales,
                       SUM(discount_amount) AS discounts,
                       SUM(quantity * unit_cost) AS cogs,
                       SUM(quantity * unit_price - discount_amount
                           - quantity * unit_cost) AS profit,
                       SUM(shipping_fee) AS shipping_fee
                FROM imported_sales
                WHERE dataset_import_id = :dataset_id
                  AND lower(status) NOT IN (
                      'cancelled', 'canceled', 'cancel', 'returned',
                      'return', 'refunded', 'refund'
                  )
                """
            ),
            {"dataset_id": dataset_id},
        ).one()
        assert database_totals.row_count == expected["realized_orders"]
        assert database_totals.gross_sales == expected["gross_sales"]
        assert database_totals.discounts == expected["discount"]
        assert database_totals.cogs == expected["cogs"]
        assert database_totals.profit == expected["profit"]
        assert database_totals.shipping_fee == expected["shipping_fee"]

    overview_response = client.get(
        f"/api/overview?dataset_id={dataset_id}"
        "&start=2024-01-01&end=2024-12-31&granularity=monthly"
    )
    assert overview_response.status_code == 200
    overview = overview_response.get_json()
    accounting = overview["accounting"]
    kpis = overview["kpis"]
    assert accounting["revenue_basis"] == "net_sales"
    assert accounting["profit_label"] == "Estimated Profit"
    assert accounting["discount_status"] == "recorded"
    assert accounting["gross_sales"] == expected["gross_sales"]
    assert accounting["discount"] == expected["discount"]
    assert accounting["net_sales"] == expected["net_sales"]
    assert accounting["cogs"] == expected["cogs"]
    assert accounting["shipping_fee"] == expected["shipping_fee"]
    assert kpis["revenue"] == expected["net_sales"]
    assert kpis["profit"] == expected["profit"]
    assert kpis["loss"] == expected["loss"]
    assert kpis["loss_orders"] == expected["loss_orders"]
    assert kpis["margin"] == round(
        expected["profit"] / expected["net_sales"] * 100, 1
    )
    assert kpis["aov"] == round(
        expected["net_sales"] / expected["realized_orders"], 2
    )
    assert kpis["orders"] == expected["orders"]
    assert kpis["realized_orders"] == expected["realized_orders"]
    assert kpis["cancelled_orders"] == expected["cancelled_orders"]
    assert kpis["returned_orders"] == expected["returned_orders"]
    assert sum(overview["trend"]["revenue"]) == expected["net_sales"]
    assert sum(overview["trend"]["profit"]) == expected["profit"]
    assert sum(overview["trend"]["loss"]) == expected["loss"]

    dashboard_response = client.get(
        f"/api/analytics/data?dataset_id={dataset_id}"
        "&start=2024-01-01&end=2024-12-31"
    )
    assert dashboard_response.status_code == 200
    dashboard = dashboard_response.get_json()
    assert dashboard["kpis"]["revenue"] == expected["gross_sales"]
    assert dashboard["kpis"]["net_sales"] == expected["net_sales"]
    assert dashboard["kpis"]["profit"] == expected["profit"]
    assert dashboard["kpis"]["average_order_value"] == round(
        expected["gross_sales"] / expected["realized_orders"], 2
    )
    assert dashboard["kpis"]["profit_margin"] == round(
        expected["profit"] / expected["net_sales"] * 100, 1
    )
    assert dashboard["profit_available"] is True
    product_profits = {
        product["product"]: product["profit"] for product in dashboard["products"]
    }
    assert product_profits == {
        product: values["profit"] for product, values in expected["products"].items()
    }
    assert sum(month["revenue"] for month in dashboard["monthly"]) == expected[
        "gross_sales"
    ]

    analysis_response = client.get(
        f"/api/datasets/imports/{dataset_id}/analytics"
    )
    assert analysis_response.status_code == 200
    analysis_sales = analysis_response.get_json()["sales"]
    monthly_revenue = {
        entry["month"]: entry["revenue"] for entry in analysis_sales["monthly_revenue"]
    }
    assert monthly_revenue == {
        month: values["gross_sales"] for month, values in expected["monthly"].items()
    }
    assert analysis_sales["yearly_revenue"] == [
        {"year": 2024, "revenue": expected["gross_sales"]}
    ]
    assert sum(monthly_revenue.values()) == sum(
        entry["revenue"] for entry in analysis_sales["yearly_revenue"]
    )

    report_response = client.get(
        f"/api/reports/data?dataset_id={dataset_id}&report_type=summary"
        "&start=2024-01-01&end=2024-12-31"
    )
    assert report_response.status_code == 200
    report_metrics = report_response.get_json()["metrics"]
    assert report_metrics["gross_sales"] == expected["gross_sales"]
    assert report_metrics["discount"] == expected["discount"]
    assert report_metrics["net_sales"] == expected["net_sales"]
    assert report_metrics["profit"] == expected["profit"]

    dashboard_page = client.get("/dashboard")
    analytics_page = client.get("/analytics")
    reports_page = client.get("/reports")
    assert dashboard_page.status_code == analytics_page.status_code == reports_page.status_code == 200
    for label in (b"Gross Revenue", b"Recorded Discounts", b"Net Revenue", b"Estimated Profit"):
        assert label in dashboard_page.data
        assert label in analytics_page.data
        assert label in reports_page.data

    report_csv = client.get(
        f"/api/reports/export.csv?dataset_id={dataset_id}&report_type=summary"
        "&start=2024-01-01&end=2024-12-31"
    )
    assert report_csv.status_code == 200
    assert b"Gross Revenue" in report_csv.data
    assert b"Estimated Profit" in report_csv.data


def test_missing_and_invalid_costs_do_not_create_financial_values(app):
    client = _authenticated_client(app)
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(
        [
            "order_id",
            "date",
            "product_name",
            "quantity",
            "unit_price",
            "Cost per unit",
            "Discount value",
        ]
    )
    writer.writerows(
        [
            ["missing-cost", "2024-01-01", "Unknown cost", 2, 10, "", 0],
            ["malformed-cost", "2024-01-02", "Text cost", 1, 20, "unknown", 5],
            ["zero-cost", "2024-01-03", "Free product", 1, 0, 0, 0],
            ["negative-cost", "2024-01-04", "Invalid cost", 1, 100, -1, 0],
            ["zero-quantity", "2024-01-05", "Invalid quantity", 0, 100, 10, 0],
            ["negative-price", "2024-01-06", "Invalid price", 1, -2, 1, 0],
            ["text-price", "2024-01-07", "Malformed price", 1, "invalid", 1, 0],
        ]
    )
    imported = _upload(
        client,
        "/api/datasets/import",
        filename="incomplete-financials.csv",
        content=output.getvalue().encode(),
        headers=_csrf_header(client),
    )
    assert imported.status_code == 201
    import_data = imported.get_json()
    dataset_id = import_data["import_id"]
    assert import_data["records_imported"] == 3
    assert import_data["quality_report"]["invalid_rows_removed"] == 4

    with app.app_context():
        rows = ImportedSale.query.filter_by(
            dataset_import_id=dataset_id
        ).order_by(ImportedSale.source_row).all()
        assert [row.unit_cost for row in rows] == [None, None, 0]
        assert [row.profit for row in rows] == [None, None, 0]
        assert [row.revenue for row in rows] == [20, 20, 0]

    response = client.get(f"/api/overview?dataset_id={dataset_id}")
    assert response.status_code == 200
    data = response.get_json()
    assert data["accounting"]["gross_sales"] == 40
    assert data["accounting"]["discount"] == 5
    assert data["accounting"]["net_sales"] == 35
    assert data["accounting"]["costs_available"] is False
    assert data["accounting"]["cogs"] is None
    assert data["accounting"]["profit_available"] is False
    assert data["kpis"]["profit"] is None
    assert data["kpis"]["loss"] is None
    assert data["kpis"]["margin"] is None

    analytics_response = client.get(
        f"/api/analytics/data?dataset_id={dataset_id}"
    )
    assert analytics_response.status_code == 200
    analytics = analytics_response.get_json()
    assert analytics["profit_available"] is False
    assert analytics["kpis"]["profit"] is None
    assert all(product["profit"] is None for product in analytics["products"])


def test_overview_defaults_to_selected_dataset_date_range_and_hides_demo_data(app):
    client = _authenticated_client(app)
    with app.app_context():
        dataset = DatasetImport(
            dataset_name="Historical overview test",
            dataset_type="csv",
            status="completed",
            is_synthetic=False,
            records_imported=1,
        )
        db.session.add(dataset)
        db.session.flush()
        db.session.add(
            ImportedSale(
                dataset_import_id=dataset.id,
                source_row=1,
                order_key="historical-order",
                customer_key="historical-customer",
                order_date=date(2017, 1, 3),
                product_key="historical-product",
                product_name="Historical product",
                category="Test",
                region="North",
                status="delivered",
                quantity=1,
                unit_price=25,
                unit_cost=10,
                revenue=25,
                profit=15,
                order_month="2017-01",
                order_year=2017,
            )
        )
        db.session.commit()
        dataset_id = dataset.id
        synthetic = DatasetImport(
            dataset_name="Hidden demo",
            dataset_type="synthetic",
            status="completed",
            is_synthetic=True,
        )
        db.session.add(synthetic)
        db.session.commit()
        synthetic_id = synthetic.id

    historical = client.get(f"/api/overview?dataset_id={dataset_id}")
    assert historical.status_code == 200
    assert historical.get_json()["kpis"]["revenue"] == 25
    assert client.get("/api/overview").get_json() == {"empty": True}
    assert client.get(
        f"/api/overview?dataset_id={synthetic_id}"
    ).get_json() == {"empty": True}


def test_csv_upload_preview_import_history_and_analytics(app, monkeypatch):
    client = _authenticated_client(app)
    headers = _csrf_header(client)
    preview = _upload(client, "/api/datasets/preview", headers=headers)
    assert preview.status_code == 200
    preview_data = preview.get_json()
    assert preview_data["quality_score"] == 75.0
    assert preview_data["column_profiles"]
    assert len(preview_data["preview"]) == 6

    imported = _upload(client, "/api/datasets/import", headers=headers)
    assert imported.status_code == 201
    import_data = imported.get_json()
    assert import_data["records_imported"] == 6
    assert import_data["quality_score"] == 75.0
    import_page = client.get("/data-import")
    assert import_page.status_code == 200
    assert (
        f'data-max-bytes="{app.config["UPLOAD_MAX_FILE_BYTES"]}"'.encode()
        in import_page.data
    )
    analytics_page = client.get(
        f"/analytics?dataset_id={import_data['import_id']}"
    )
    assert analytics_page.status_code == 200
    assert b"Executive Overview" in analytics_page.data
    assert client.get("/insights").status_code == 200

    analysis = client.get(
        f"/api/datasets/imports/{import_data['import_id']}/analytics"
    )
    assert analysis.status_code == 200
    metrics = analysis.get_json()
    assert metrics["sales"]["revenue"] == 1110
    assert metrics["sales"]["orders"] == 5
    assert metrics["sales"]["profit"] is None
    assert metrics["sales"]["yearly_revenue"] == [{"year": 2024, "revenue": 1110}]
    assert metrics["customers"]["repeat_customer_rate"] == 66.7
    assert metrics["products"]["top_products"][0]["product_name"] == "Device E"

    history = client.get("/api/datasets/imports").get_json()["imports"]
    assert history[0]["status"] == "completed"
    assert history[0]["records_imported"] == 6

    dashboard = client.get("/dashboard")
    assert b'data-dataset-type="csv"' in dashboard.data
    overview = client.get(
        "/api/overview?dataset_id={}&start=2024-01-01&end=2024-12-31".format(
            import_data["import_id"]
        )
    )
    assert overview.status_code == 200
    assert overview.get_json()["kpis"]["revenue"] == 1110
    assert overview.get_json()["kpis"]["profit"] is None
    assert overview.get_json()["accounting"]["costs_available"] is True
    assert overview.get_json()["accounting"]["profit_available"] is False
    assert overview.get_json()["accounting"]["net_sales"] is None

    dashboard_data = client.get(
        f"/api/analytics/data?dataset_id={import_data['import_id']}"
        "&start=2024-01-01&end=2024-12-31"
    )
    assert dashboard_data.status_code == 200
    data = dashboard_data.get_json()
    assert data["kpis"]["profit_margin"] is None
    assert data["customer_summary"]["repeat_rate_percent"] == 66.7
    assert "credit_card" in data["filters"]["payment_types"]

    filtered = client.get(
        f"/api/analytics/data?dataset_id={import_data['import_id']}"
        "&start=2024-01-01&end=2024-12-31&category=Home&region=South"
    ).get_json()
    assert filtered["kpis"]["revenue"] == 70
    assert filtered["kpis"]["orders"] == 2
    assert filtered["kpis"]["profit"] is None
    category_filtered = client.get(
        f"/api/analytics/data?dataset_id={import_data['import_id']}"
        "&start=2024-01-01&end=2024-12-31&category=Home"
    ).get_json()
    assert category_filtered["kpis"]["revenue"] == 70
    region_filtered = client.get(
        f"/api/analytics/data?dataset_id={import_data['import_id']}"
        "&start=2024-01-01&end=2024-12-31&region=East"
    ).get_json()
    assert region_filtered["kpis"]["revenue"] == 1000
    date_filtered = client.get(
        f"/api/analytics/data?dataset_id={import_data['import_id']}"
        "&start=2024-03-01&end=2024-03-31"
    ).get_json()
    assert date_filtered["kpis"]["revenue"] == 30
    invalid_dates = client.get(
        f"/api/analytics/data?dataset_id={import_data['import_id']}"
        "&start=2024-12-31&end=2024-01-01"
    )
    assert invalid_dates.status_code == 400

    payment_filtered = client.get(
        f"/api/analytics/data?dataset_id={import_data['import_id']}"
        "&start=2024-01-01&end=2024-12-31&payment_type=credit_card"
    ).get_json()
    assert payment_filtered["kpis"]["revenue"] == 1050
    assert payment_filtered["kpis"]["orders"] == 3

    for path in (
        "/analytics",
        "/analytics/sales",
        "/analytics/customers",
        "/analytics/products",
        "/analytics/profit",
        "/analytics/geography",
    ):
        assert client.get(path).status_code == 200

    exported = client.get(
        f"/api/analytics/export.csv?dataset_id={import_data['import_id']}"
        "&start=2024-01-01&end=2024-12-31&category=Home"
    )
    assert exported.status_code == 200
    assert exported.mimetype == "text/csv"
    assert len(exported.data.decode().splitlines()) == 3

    with app.app_context():
        sale = ImportedSale.query.filter_by(
            dataset_import_id=import_data["import_id"]
        ).first()
        sale.product_name = "=Formula"
        db.session.commit()
    formula_export = client.get(
        f"/api/analytics/export.csv?dataset_id={import_data['import_id']}"
    )
    assert "'=Formula" in formula_export.get_data(as_text=True)

    monkeypatch.setattr(web_routes, "MAX_ANALYTICS_EXPORT_ROWS", 5)
    oversized = client.get(
        f"/api/analytics/export.csv?dataset_id={import_data['import_id']}"
    )
    assert oversized.status_code == 413
    assert "not silently truncated" in oversized.get_json()["error"]

    monkeypatch.setattr(web_routes, "MAX_ANALYTICS_EXPORT_ROWS", 10_000)
    monkeypatch.setattr(web_routes, "MAX_EXPORT_BYTES", 16)
    oversized_bytes = client.get(
        f"/api/analytics/export.csv?dataset_id={import_data['import_id']}"
    )
    assert oversized_bytes.status_code == 413
    assert "4 MiB response limit" in oversized_bytes.get_json()["error"]


def test_upload_file_size_boundary_and_multipart_mime_are_handled(app):
    client = _authenticated_client(app)
    headers = _csrf_header(client)
    max_file_bytes = 2 * 1024
    app.config["UPLOAD_MAX_FILE_BYTES"] = max_file_bytes
    app.config["MAX_CONTENT_LENGTH"] = max_file_bytes + 64 * 1024

    response = client.post(
        "/api/datasets/preview",
        data={
            "file": (
                io.BytesIO(_sized_valid_csv(max_file_bytes)),
                "sales.csv",
                "application/octet-stream",
            )
        },
        headers=headers,
        content_type="multipart/form-data",
    )
    assert response.status_code == 200

    too_large = _upload(
        client,
        "/api/datasets/preview",
        content=_sized_valid_csv(max_file_bytes + 1),
        headers=headers,
    )
    assert too_large.status_code == 413
    assert "Choose a smaller file" in too_large.get_json()["error"]


def test_oversized_upload_request_has_a_clear_error_response(app):
    client = _authenticated_client(app)
    headers = _csrf_header(client)
    app.config["MAX_CONTENT_LENGTH"] = 1024
    app.config["UPLOAD_MAX_FILE_BYTES"] = 512

    response = _upload(
        client,
        "/api/datasets/preview",
        content=_sized_valid_csv(2048),
        headers=headers,
    )

    assert response.status_code == 413
    assert "Upload request is too large" in response.get_json()["error"]


def test_upload_extension_text_and_row_count_limits(monkeypatch):
    with pytest.raises(CSVValidationError, match=r"\.csv or \.xlsx"):
        prepare_upload(b"not important", "sales.txt")
    with pytest.raises(CSVValidationError, match="valid text"):
        prepare_upload(b"\x00\x01\x02", "sales.csv")

    monkeypatch.setattr(data_processing, "MAX_CSV_ROWS", 2)
    rows = (
        "order_id,order_date,product_name,quantity,unit_price\n"
        "one,2024-01-01,First,1,10\n"
        "two,2024-01-02,Second,1,20\n"
    ).encode()
    assert len(prepare_upload(rows, "sales.csv").frame) == 2
    with pytest.raises(CSVValidationError, match="at most 2 data rows"):
        prepare_upload(rows + b"three,2024-01-03,Third,1,30\n", "sales.csv")


def test_xlsx_row_count_limit_accepts_boundary_and_rejects_one_more(monkeypatch):
    def workbook_with_rows(row_count):
        workbook = Workbook()
        sheet = workbook.active
        sheet.append(
            ["order_id", "order_date", "product_name", "quantity", "unit_price"]
        )
        for row_number in range(row_count):
            sheet.append(
                [
                    f"order-{row_number}",
                    "2024-01-01",
                    f"Product {row_number}",
                    1,
                    10,
                ]
            )
        content = io.BytesIO()
        workbook.save(content)
        return content.getvalue()

    monkeypatch.setattr(data_processing, "MAX_CSV_ROWS", 2)

    accepted = prepare_upload(workbook_with_rows(2), "sales.xlsx")
    assert len(accepted.frame) == 2
    with pytest.raises(CSVValidationError, match="at most 2 data rows"):
        prepare_upload(workbook_with_rows(3), "sales.xlsx")


def test_malformed_and_expanding_xlsx_files_are_rejected(monkeypatch):
    with pytest.raises(CSVValidationError, match="not a readable"):
        prepare_upload(b"not a workbook", "sales.xlsx")

    malformed = io.BytesIO()
    with zipfile.ZipFile(malformed, "w") as archive:
        archive.writestr("[Content_Types].xml", b"types")
    with pytest.raises(CSVValidationError, match="not a valid"):
        prepare_upload(malformed.getvalue(), "sales.xlsx")

    expansion = io.BytesIO()
    with zipfile.ZipFile(expansion, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", b"x" * 60)
        archive.writestr("xl/workbook.xml", b"y" * 60)
    monkeypatch.setattr(data_processing, "MAX_XLSX_UNCOMPRESSED_BYTES", 100)
    with pytest.raises(CSVValidationError, match="50 MiB limit"):
        prepare_upload(expansion.getvalue(), "sales.xlsx")


def _minimal_xlsx_bytes():
    workbook = io.BytesIO()
    with zipfile.ZipFile(workbook, "w") as archive:
        archive.writestr("[Content_Types].xml", b"types")
        archive.writestr("xl/workbook.xml", b"workbook")
        archive.writestr("xl/worksheets/sheet1.xml", b"sheet")
    return workbook.getvalue()


def _mark_zip_entry_encrypted(content, filename):
    archive = bytearray(content)
    filename_bytes = filename.encode()
    records = (
        (b"PK\x03\x04", 30, 26, 28, 6, None),
        (b"PK\x01\x02", 46, 28, 30, 8, 32),
    )
    modified_records = 0
    for (
        signature,
        header_size,
        name_length_offset,
        extra_length_offset,
        flag_offset,
        comment_length_offset,
    ) in records:
        record_start = archive.find(signature)
        while record_start >= 0:
            name_length = int.from_bytes(
                archive[record_start + name_length_offset : record_start + name_length_offset + 2],
                "little",
            )
            extra_length = int.from_bytes(
                archive[record_start + extra_length_offset : record_start + extra_length_offset + 2],
                "little",
            )
            comment_length = (
                int.from_bytes(
                    archive[
                        record_start + comment_length_offset :
                        record_start + comment_length_offset + 2
                    ],
                    "little",
                )
                if comment_length_offset is not None
                else 0
            )
            name_start = record_start + header_size
            entry_name = archive[name_start : name_start + name_length]
            if entry_name == filename_bytes:
                flag_start = record_start + flag_offset
                flags = int.from_bytes(archive[flag_start : flag_start + 2], "little")
                archive[flag_start : flag_start + 2] = (flags | 0x1).to_bytes(
                    2, "little"
                )
                modified_records += 1
            record_start = archive.find(
                signature,
                name_start + name_length + extra_length + comment_length,
            )
    assert modified_records == 2
    return bytes(archive)


def test_encrypted_xlsx_is_rejected():
    encrypted = _mark_zip_entry_encrypted(
        _minimal_xlsx_bytes(),
        "xl/workbook.xml",
    )

    with pytest.raises(
        CSVValidationError,
        match="not a valid, unencrypted Excel workbook",
    ):
        prepare_upload(encrypted, "sales.xlsx")


def test_xlsx_with_duplicate_zip_entries_is_rejected():
    duplicate = io.BytesIO()
    with zipfile.ZipFile(duplicate, "w") as archive:
        archive.writestr("[Content_Types].xml", b"types")
        archive.writestr("xl/workbook.xml", b"workbook")
        archive.writestr("xl/worksheets/sheet1.xml", b"sheet")
        with pytest.warns(UserWarning, match="Duplicate name"):
            archive.writestr("xl/workbook.xml", b"duplicate")

    with pytest.raises(
        CSVValidationError,
        match="not a valid, unencrypted Excel workbook",
    ):
        prepare_upload(duplicate.getvalue(), "sales.xlsx")


def test_xlsx_zip_entry_limit_is_enforced(monkeypatch):
    monkeypatch.setattr(data_processing, "MAX_XLSX_ZIP_ENTRIES", 2)

    with pytest.raises(CSVValidationError, match="too many internal files"):
        prepare_upload(_minimal_xlsx_bytes(), "sales.xlsx")


def test_invalid_csv_is_rejected_and_recorded(app):
    client = _authenticated_client(app)
    response = _upload(
        client,
        "/api/datasets/import",
        content=b"wrong,columns\n1,2\n",
        headers=_csrf_header(client),
    )

    assert response.status_code == 400
    assert "Missing required column" in response.get_json()["error"]
    history = client.get("/api/datasets/imports").get_json()["imports"]
    assert history[0]["status"] == "failed"
    assert history[0]["records_imported"] == 0


def test_business_query_library_has_25_executable_queries(app):
    query_file = Path(__file__).parents[1] / "docs" / "business_queries.sql"
    sql = query_file.read_text(encoding="utf-8")
    queries = re.findall(r"(?ms)^-- Query \d+:.*?\n(.*?);", sql)
    assert len(queries) >= 25

    with app.app_context():
        customer = Customer(external_id="sql-customer", customer_unique_id="sql-unique")
        seller = Seller(external_id="sql-seller", state="SP")
        product = Product(
            external_id="sql-product",
            name="SQL Test Product",
            category="Test",
        )
        order = Order(
            external_id="sql-order",
            customer=customer,
            order_date=date(2024, 1, 15),
            status="delivered",
        )
        order.items.append(
            OrderItem(
                product=product,
                seller=seller,
                item_number=1,
                qty=2,
                price=10,
                freight_value=1,
            )
        )
        db.session.add_all([customer, seller, product, order])
        db.session.commit()

        for query in queries:
            db.session.execute(text(query)).all()


def test_olist_payment_and_category_filters_do_not_duplicate_order_revenue(app):
    with app.app_context():
        customer = Customer(external_id="olist-filter-customer", region="South")
        seller = Seller(external_id="olist-filter-seller", state="SP")
        book = Product(
            external_id="olist-filter-book",
            name="Filter book",
            category="Books",
            est_cost=5,
        )
        lamp = Product(
            external_id="olist-filter-lamp",
            name="Filter lamp",
            category="Home",
            est_cost=10,
        )
        order = Order(
            external_id="olist-filter-order",
            customer=customer,
            order_date=date(2024, 1, 15),
            status="delivered",
        )
        order.items.extend(
            [
                OrderItem(
                    product=book,
                    seller=seller,
                    item_number=1,
                    qty=2,
                    price=10,
                ),
                OrderItem(
                    product=lamp,
                    seller=seller,
                    item_number=2,
                    qty=1,
                    price=20,
                ),
            ]
        )
        order.payments.extend(
            [
                Payment(sequence=1, payment_type="credit_card", value=25),
                Payment(sequence=2, payment_type="voucher", value=15),
            ]
        )
        imported = DatasetImport(
            dataset_name="Olist filter test",
            dataset_type="olist",
            is_synthetic=False,
            records_imported=1,
        )
        db.session.add_all([customer, seller, book, lamp, order, imported])
        db.session.commit()
        dataset_id = imported.id

    client = _authenticated_client(app)
    response = client.get(
        f"/api/analytics/data?dataset_id={dataset_id}"
        "&start=2024-01-01&end=2024-12-31&category=Books"
        "&region=South&payment_type=credit_card"
    )
    assert response.status_code == 200
    data = response.get_json()
    assert data["kpis"]["revenue"] == 20
    assert data["kpis"]["profit"] is None
    assert data["payments"] == [{"payment_type": "credit_card", "value": 25}]

    overview = client.get(
        f"/api/overview?dataset_id={dataset_id}"
        "&start=2024-01-01&end=2024-12-31"
    )
    assert overview.status_code == 200
    accounting = overview.get_json()["accounting"]
    assert accounting["gross_sales"] == 40
    assert accounting["costs_available"] is True
    assert accounting["cogs"] == 20
    assert accounting["discount_status"] == "not_provided"
    assert accounting["net_sales"] is None
    assert accounting["profit_available"] is False
