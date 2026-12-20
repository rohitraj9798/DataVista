import csv
import io
from datetime import date, datetime

import pytest
from openpyxl import load_workbook
from werkzeug.security import generate_password_hash

from datavista import create_app
from datavista import reporting
from datavista.extensions import db
from datavista.models import (
    Customer,
    DatasetImport,
    ImportedSale,
    Order,
    OrderItem,
    Product,
    User,
)
from docs import routes as web_routes


@pytest.fixture
def app():
    return create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "phase-eight-test-secret",
            "SQLALCHEMY_DATABASE_URI": "sqlite://",
            "AUTO_INIT_DB": True,
            "SEED_DEMO_DATA": False,
            "WTF_CSRF_ENABLED": True,
        }
    )


def _insert_sale(dataset_id, row, order, customer, product, product_name, region, when, revenue, cost, status="delivered"):
    db.session.add(
        ImportedSale(
            dataset_import_id=dataset_id,
            source_row=row,
            order_key=order,
            customer_key=customer,
            order_date=when,
            product_key=product,
            product_name=product_name,
            category="Books" if product == "p1" else "Home",
            region=region,
            status=status,
            quantity=1,
            unit_price=revenue,
            unit_cost=cost,
            discount_amount=0,
            revenue=revenue,
            profit=revenue - cost if cost is not None else None,
            order_month=when.strftime("%Y-%m"),
            order_year=when.year,
        )
    )


def _seed(app):
    with app.app_context():
        dataset = DatasetImport(
            dataset_name="Reporting test data",
            original_filename="reporting.csv",
            dataset_type="csv",
            status="completed",
            is_synthetic=False,
            records_imported=5,
            quality_score=100,
        )
        user = User(
            name="Report Analyst",
            email="reports@example.com",
            password_hash=generate_password_hash("test-password"),
            role="data_analyst",
        )
        db.session.add_all([dataset, user])
        db.session.flush()
        _insert_sale(dataset.id, 1, "o1", "c1", "p1", "=Formula", "North", date(2024, 1, 5), 20, 8)
        _insert_sale(dataset.id, 2, "o1", "c1", "p2", "Lamp", "North", date(2024, 1, 5), 5, 2)
        _insert_sale(dataset.id, 3, "o2", "c1", "p2", "Lamp", "North", date(2024, 2, 5), 20, 6)
        _insert_sale(dataset.id, 4, "o3", "c2", "p3", "Chair", "South", date(2024, 2, 7), 30, 10)
        _insert_sale(dataset.id, 5, "o4", "c2", "p4", "Desk", "East", date(2024, 3, 5), 40, 20)
        _insert_sale(dataset.id, 6, "cancelled-order", "c2", "p2", "Lamp", "North", date(2024, 2, 10), 100, 50, "canceled")
        db.session.commit()
        return dataset.id, user.id


def _client(app, user_id):
    client = app.test_client()
    with client.session_transaction() as session:
        session["uid"] = user_id
    return client


def test_summary_month_week_customer_product_and_geography_reports_use_real_rows(app):
    dataset_id, user_id = _seed(app)
    client = _client(app, user_id)
    page = client.get(f"/reports?dataset_id={dataset_id}")
    assert page.status_code == 200
    assert b"Reports, grounded in your data." in page.data
    url = f"/api/reports/data?dataset_id={dataset_id}"

    summary = client.get(url + "&report_type=summary").get_json()
    assert summary["status"] == "ready"
    assert summary["metrics"]["revenue"] == 115
    assert summary["metrics"]["profit"] == 69
    assert summary["metrics"]["orders"] == 4
    assert summary["metrics"]["customers"] == 2
    assert summary["metrics"]["cancelled_orders"] == 1
    assert summary["metrics"]["cancellation_rate_percent"] == 20
    assert summary["summary"].startswith("2024-01-05 through 2024-03-05: 115.00")
    assert [row["period"] for row in summary["rows"]] == ["2024-01", "2024-02", "2024-03"]

    monthly = client.get(url + "&report_type=monthly&year=2024&month=2").get_json()
    assert monthly["period"] == {"start": "2024-02-01", "end": "2024-02-29"}
    assert monthly["metrics"]["revenue"] == 50
    assert monthly["rows"] == [
        {"period": "2024-02", "orders": 2, "customers": 2, "revenue": 50.0, "profit": 34.0}
    ]
    assert "100.0% higher" in monthly["summary"]
    future = client.get(
        url + "&report_type=monthly&year=2025&month=1"
    ).get_json()
    assert future["status"] == "no_data"
    assert future["rows"] == []
    assert future["summary"].startswith("No database records were found")

    weekly = client.get(
        url + "&report_type=weekly&start=2024-02-01&end=2024-02-07"
    ).get_json()
    assert weekly["metrics"]["revenue"] == 50
    assert len(weekly["rows"]) == 7
    assert sum(row["revenue"] for row in weekly["rows"]) == 50

    customers = client.get(url + "&report_type=customers").get_json()
    assert customers["rows"][0]["customer_id"] == "c2"
    assert customers["rows"][0]["revenue"] == 70
    assert customers["rows"][1]["orders"] == 2

    products = client.get(url + "&report_type=products").get_json()
    assert products["rows"][0]["product"] == "Desk"
    assert products["row_count"] == 4

    geography = client.get(url + "&report_type=geography").get_json()
    assert geography["rows"][0]["region"] == "North"
    assert geography["rows"][0]["revenue"] == 45
    assert geography["map_points"] == [
        {"region": "North", "revenue": 45.0, "x": 190, "y": 105},
        {"region": "South", "revenue": 30.0, "x": 255, "y": 430},
    ]
    assert "approximate" in geography["map_note"]


def test_interactive_report_data_rejects_source_rows_above_limit(app, monkeypatch):
    dataset_id, user_id = _seed(app)
    client = _client(app, user_id)
    path = f"/api/reports/data?dataset_id={dataset_id}&report_type=summary"

    monkeypatch.setattr(web_routes, "MAX_REPORT_EXPORT_ROWS", 6)
    within_limit = client.get(path)
    assert within_limit.status_code == 200
    assert within_limit.get_json()["metrics"]["revenue"] == 115

    monkeypatch.setattr(web_routes, "MAX_REPORT_EXPORT_ROWS", 5)
    over_limit = client.get(path)
    assert over_limit.status_code == 413
    error = over_limit.get_json()["error"]
    assert "source rows" in error
    assert "smaller dataset" in error
    assert "not silently truncated" in error


def test_csv_and_pdf_exports_cover_every_report_type_and_protect_csv_formulas(app):
    dataset_id, user_id = _seed(app)
    client = _client(app, user_id)
    for report_type in ("summary", "monthly", "weekly", "customers", "products", "geography"):
        params = (
            f"dataset_id={dataset_id}&report_type={report_type}"
            "&start=2024-01-01&end=2024-03-31"
        )
        csv_response = client.get(f"/api/reports/export.csv?{params}")
        assert csv_response.status_code == 200
        assert csv_response.mimetype == "text/csv"
        csv_rows = list(csv.reader(io.StringIO(csv_response.get_data(as_text=True))))
        assert len(csv_rows) > 1

        pdf_response = client.get(f"/api/reports/export.pdf?{params}")
        assert pdf_response.status_code == 200
        assert pdf_response.mimetype == "application/pdf"
        assert pdf_response.data.startswith(b"%PDF-")
        assert len(pdf_response.data) > 500

    products_csv = client.get(
        f"/api/reports/export.csv?dataset_id={dataset_id}&report_type=products"
    ).get_data(as_text=True)
    assert "'=Formula" in products_csv


def test_report_exports_reject_datasets_above_source_row_limits(app, monkeypatch):
    dataset_id, user_id = _seed(app)
    client = _client(app, user_id)
    monkeypatch.setattr(web_routes, "MAX_REPORT_EXPORT_ROWS", 5)
    monkeypatch.setattr(web_routes, "MAX_PDF_SOURCE_ROWS", 5)
    monkeypatch.setattr(web_routes, "MAX_EXCEL_EXPORT_ROWS", 5)
    base = f"dataset_id={dataset_id}"

    responses = [
        client.get(f"/api/reports/export.csv?{base}"),
        client.get(f"/api/reports/export.pdf?{base}"),
        client.get(f"/api/reports/export.xlsx?{base}"),
    ]

    assert [response.status_code for response in responses] == [413, 413, 413]
    assert all(
        "not silently truncated" in response.get_json()["error"]
        for response in responses
    )


def test_report_export_byte_limits_and_excel_temporary_file_cleanup(
    app, monkeypatch
):
    dataset_id, user_id = _seed(app)
    client = _client(app, user_id)
    opened_streams = []
    original_temporary_file = reporting.tempfile.TemporaryFile

    def tracked_temporary_file(*args, **kwargs):
        stream = original_temporary_file(*args, **kwargs)
        opened_streams.append(stream)
        return stream

    monkeypatch.setattr(
        reporting.tempfile,
        "TemporaryFile",
        tracked_temporary_file,
    )
    xlsx_path = f"/api/reports/export.xlsx?dataset_id={dataset_id}"
    successful_excel = client.get(xlsx_path)
    assert successful_excel.status_code == 200
    assert opened_streams[-1].closed

    monkeypatch.setattr(web_routes, "MAX_EXPORT_BYTES", 32)
    csv_response = client.get(
        f"/api/reports/export.csv?dataset_id={dataset_id}"
    )
    pdf_response = client.get(
        f"/api/reports/export.pdf?dataset_id={dataset_id}"
    )
    excel_response = client.get(xlsx_path)

    assert [csv_response.status_code, pdf_response.status_code, excel_response.status_code] == [
        413,
        413,
        413,
    ]
    assert opened_streams[-1].closed
    assert "response limit" in excel_response.get_json()["error"]


def test_report_export_response_byte_limit_boundaries(app, monkeypatch):
    dataset_id, user_id = _seed(app)
    client = _client(app, user_id)
    original_workbook = reporting.Workbook

    def workbook_with_stable_metadata():
        workbook = original_workbook()
        workbook.properties.created = datetime(2000, 1, 1)
        workbook.properties.modified = datetime(2000, 1, 1)
        return workbook

    monkeypatch.setattr(reporting, "Workbook", workbook_with_stable_metadata)
    base = f"/api/reports/export.csv?dataset_id={dataset_id}"
    paths = (
        base,
        f"/api/reports/export.pdf?dataset_id={dataset_id}",
        f"/api/reports/export.xlsx?dataset_id={dataset_id}",
    )

    for path in paths:
        monkeypatch.setattr(web_routes, "MAX_EXPORT_BYTES", reporting.MAX_EXPORT_BYTES)
        baseline = client.get(path)
        assert baseline.status_code == 200
        byte_limit = len(baseline.data)

        monkeypatch.setattr(web_routes, "MAX_EXPORT_BYTES", byte_limit)
        exact_limit = client.get(path)
        assert exact_limit.status_code == 200
        assert len(exact_limit.data) == byte_limit

        monkeypatch.setattr(web_routes, "MAX_EXPORT_BYTES", byte_limit - 1)
        one_byte_over = client.get(path)
        assert one_byte_over.status_code == 413


def test_reports_reject_invalid_requests_unauthorized_and_synthetic_datasets(app):
    dataset_id, user_id = _seed(app)
    client = _client(app, user_id)
    base = f"/api/reports/data?dataset_id={dataset_id}"

    assert client.get(base + "&report_type=unknown").status_code == 400
    assert client.get(base + "&report_type=monthly&month=13").status_code == 400
    assert client.get(base + "&start=2024-03-01&end=2024-02-01").status_code == 400
    assert client.get("/api/reports/data").status_code == 400

    with app.app_context():
        synthetic = DatasetImport(
            dataset_name="Synthetic only",
            dataset_type="csv",
            status="completed",
            is_synthetic=True,
        )
        db.session.add(synthetic)
        db.session.commit()
        synthetic_id = synthetic.id
    assert client.get(f"/api/reports/data?dataset_id={synthetic_id}").status_code == 404

    anonymous = app.test_client()
    assert anonymous.get(base).status_code == 401
    assert anonymous.get(f"/api/reports/export.pdf?dataset_id={dataset_id}").status_code == 401


def test_profit_is_unavailable_when_selected_rows_lack_costs(app):
    dataset_id, user_id = _seed(app)
    with app.app_context():
        incomplete = DatasetImport(
            dataset_name="Incomplete cost report",
            dataset_type="csv",
            status="completed",
            is_synthetic=False,
            records_imported=1,
        )
        db.session.add(incomplete)
        db.session.flush()
        _insert_sale(
            incomplete.id,
            1,
            "no-cost-order",
            "no-cost-customer",
            "no-cost-product",
            "No Cost",
            "West",
            date(2024, 2, 1),
            50,
            None,
        )
        db.session.commit()
        incomplete_id = incomplete.id

    report = _client(app, user_id).get(
        f"/api/reports/data?dataset_id={incomplete_id}&report_type=summary"
    ).get_json()
    assert report["metrics"]["revenue"] == 50
    assert report["metrics"]["profit"] is None
    assert report["metrics"]["profit_available"] is False
    assert "Estimated profit is unavailable" in report["summary"]


def test_olist_reports_use_normalized_database_and_label_brl(app):
    with app.app_context():
        dataset = DatasetImport(
            dataset_name="Olist reporting data",
            dataset_type="olist",
            status="completed",
            is_synthetic=False,
            records_imported=1,
        )
        customer = Customer(
            external_id="olist-customer",
            customer_unique_id="olist-unique-customer",
            region="Southeast",
            state="SP",
        )
        product = Product(
            external_id="olist-product",
            name="Olist product",
            category="Kitchen",
        )
        order = Order(
            external_id="olist-order",
            customer=customer,
            order_date=date(2024, 5, 1),
            status="delivered",
        )
        order.items.append(
            OrderItem(
                product=product,
                item_number=1,
                qty=2,
                price=15,
                freight_value=0,
            )
        )
        db.session.add_all([dataset, customer, product, order])
        db.session.commit()
        dataset_id = dataset.id
        user = User(
            name="Olist Analyst",
            email="olist-reports@example.com",
            password_hash=generate_password_hash("test-password"),
            role="data_analyst",
        )
        db.session.add(user)
        db.session.commit()
        user_id = user.id

    client = _client(app, user_id)
    report = client.get(
        f"/api/reports/data?dataset_id={dataset_id}&report_type=geography"
    ).get_json()
    assert report["currency"] == "BRL"
    assert report["metrics"]["revenue"] == 30
    assert report["metrics"]["profit"] is None
    assert report["rows"][0]["region"] == "Southeast"
    assert report["map_points"][0]["region"] == "Southeast"


def test_excel_workbook_has_all_sheets_and_reconciles_financials(app):
    dataset_id, user_id = _seed(app)
    client = _client(app, user_id)
    response = client.get(
        f"/api/reports/export.xlsx?dataset_id={dataset_id}"
        "&report_type=summary&start=2024-01-01&end=2024-03-31"
    )
    assert response.status_code == 200
    assert response.mimetype == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

    workbook = load_workbook(io.BytesIO(response.data), data_only=True)
    assert workbook.sheetnames == [
        "Executive Summary",
        "Sales Overview",
        "Monthly Revenue",
        "Product Performance",
        "Customer Analysis",
        "Profit & Loss",
        "Order Details",
    ]

    executive = workbook["Executive Summary"]
    values = {
        executive.cell(row=row, column=1).value:
        executive.cell(row=row, column=2).value
        for row in range(5, 17)
    }
    assert values["Gross Revenue"] == 115
    assert values["Recorded Discounts"] == 0
    assert values["Net Revenue"] == 115
    assert values["COGS"] == 46
    assert values["Estimated Profit"] == 69
    assert values["Estimated Loss"] == 0
    assert abs(values["Profit Margin"] - 60.0) < 0.01
    assert values["Average Order Value"] == 28.75
    assert values["All Orders"] == 5
    assert values["Realized Orders"] == 4
    assert values["All Orders"] == (
        values["Realized Orders"]
        + values["Cancelled Orders"]
        + values["Returned Orders"]
    )
    assert values["Cancelled Orders"] == 1
    assert values["Returned Orders"] == 0

    monthly = workbook["Monthly Revenue"]
    assert monthly.freeze_panes == "A5"
    assert monthly.auto_filter.ref
    assert monthly.max_row >= 6

    pnl = workbook["Profit & Loss"]
    pnl_values = {
        pnl.cell(row=row, column=1).value:
        (pnl.cell(row=row, column=2).value, pnl.cell(row=row, column=3).value)
        for row in range(5, 13)
    }
    assert pnl_values["Gross Revenue"][0] == 115
    assert pnl_values["Net Revenue"][0] == 115
    assert pnl_values["COGS"][0] == 46
    assert pnl_values["Estimated Profit"][0] == 69

    product = workbook["Product Performance"]
    formulas = [
        product.cell(row=row, column=2).value
        for row in range(5, product.max_row + 1)
    ]
    assert "'=Formula" in formulas


def test_excel_missing_costs_empty_data_and_unauthorized_access(app):
    dataset_id, user_id = _seed(app)
    client = _client(app, user_id)

    with app.app_context():
        incomplete = DatasetImport(
            dataset_name="Incomplete Excel cost report",
            dataset_type="csv",
            status="completed",
            is_synthetic=False,
            records_imported=1,
        )
        db.session.add(incomplete)
        db.session.flush()
        _insert_sale(
            incomplete.id,
            1,
            "missing-cost",
            "missing-cost-customer",
            "missing-cost-product",
            "Missing Cost",
            "West",
            date(2024, 2, 1),
            50,
            None,
        )
        db.session.commit()
        incomplete_id = incomplete.id

    missing_response = client.get(
        f"/api/reports/export.xlsx?dataset_id={incomplete_id}"
        "&report_type=summary&start=2024-02-01&end=2024-02-01"
    )
    assert missing_response.status_code == 200
    workbook = load_workbook(io.BytesIO(missing_response.data), data_only=True)
    pnl = workbook["Profit & Loss"]
    pnl_values = {
        pnl.cell(row=row, column=1).value:
        (pnl.cell(row=row, column=2).value, pnl.cell(row=row, column=3).value)
        for row in range(5, 13)
    }
    assert pnl_values["Gross Revenue"][0] == 50
    assert pnl_values["Estimated Profit"][1] == "Unavailable"
    assert pnl_values["Estimated Loss"][1] == "Unavailable"

    empty_response = client.get(
        f"/api/reports/export.xlsx?dataset_id={dataset_id}"
        "&report_type=summary&start=2025-01-01&end=2025-01-31"
    )
    assert empty_response.status_code == 200
    empty_workbook = load_workbook(io.BytesIO(empty_response.data), data_only=True)
    assert len(empty_workbook.sheetnames) == 7
    assert empty_workbook["Executive Summary"]["B5"].value == 0

    anonymous = app.test_client()
    assert anonymous.get(
        f"/api/reports/export.xlsx?dataset_id={dataset_id}"
    ).status_code == 401

    invalid = client.get(
        f"/api/reports/export.xlsx?dataset_id={dataset_id}"
        "&start=2024-03-01&end=2024-02-01"
    )
    assert invalid.status_code == 400
