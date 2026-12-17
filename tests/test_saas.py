import io
import math
import re
import sqlite3
from datetime import date
from pathlib import Path

import pytest
from openpyxl import Workbook
from werkzeug.security import generate_password_hash

from datavista import create_app
from datavista.billing import import_limit_error, start_subscription
from datavista.extensions import db
from datavista.models import (
    AuditLog,
    Company,
    Customer,
    DatasetImport,
    ErrorEvent,
    ImportedSale,
    Order,
    ScheduledReport,
    Product,
    Subscription,
    User,
)
from datavista.tenancy import TenantIsolationError
from scripts.db_backup import backup_database, restore_database
from datavista.scheduled_reports import generate_scheduled_reports


@pytest.fixture
def app(tmp_path):
    return create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "saas-test-secret",
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 'saas.db'}",
            "AUTO_INIT_DB": True,
            "SEED_DEMO_DATA": False,
            "WTF_CSRF_ENABLED": True,
        }
    )


def _create_company_user(app, name, email, role):
    with app.app_context():
        company = Company(name=name, slug=f"{name.lower()}-{email.split('@')[0]}")
        db.session.add(company)
        db.session.flush()
        user = User(
            name=email.split("@")[0],
            email=email,
            password_hash=generate_password_hash("SecurePass123!"),
            role=role,
            company_id=company.id,
        )
        db.session.add(user)
        db.session.add(
            Subscription(
                company_id=company.id,
                plan="free",
                status="active",
            )
        )
        db.session.commit()
        return company.id, user.id


def _client_for_user(app, user_id, company_id):
    client = app.test_client()
    with client.session_transaction() as browser_session:
        browser_session["uid"] = user_id
        browser_session["company_id"] = company_id
    return client


def _csrf(client, path="/dashboard"):
    response = client.get(path)
    assert response.status_code == 200
    token = re.search(rb'<meta name="csrf-token" content="([^"]+)"', response.data)
    assert token is not None
    return token.group(1).decode()


def _create_tenant_dataset(company_id, name, order_key, unit_price):
    dataset = DatasetImport(
        company_id=company_id,
        dataset_name=name,
        dataset_type="csv",
        status="completed",
        is_synthetic=False,
        records_imported=1,
    )
    db.session.add(dataset)
    db.session.flush()
    db.session.add(
        ImportedSale(
            company_id=company_id,
            dataset_import_id=dataset.id,
            source_row=2,
            order_key=order_key,
            customer_key=f"{order_key}-customer",
            order_date=date(2024, 1, 2),
            product_key=f"{order_key}-product",
            product_name=f"{order_key} product",
            status="delivered",
            quantity=1,
            unit_price=unit_price,
            unit_cost=2,
            discount_amount=1,
            revenue=unit_price,
            profit=unit_price - 3,
            order_month="2024-01",
            order_year=2024,
        )
    )
    db.session.commit()
    return dataset.id


def test_registration_creates_company_owner_subscription_and_audit(app):
    client = app.test_client()
    token = _csrf(client, "/register")
    response = client.post(
        "/register",
        data={
            "csrf_token": token,
            "name": "Owner",
            "company_name": "Northwind Retail",
            "email": "owner@northwind.example",
            "password": "SecurePass123!",
            "role": "admin",
        },
    )
    assert response.status_code == 302
    with app.app_context():
        owner = User.query.filter_by(email="owner@northwind.example").one()
        assert owner.role == "business_owner"
        assert owner.company.name == "Northwind Retail"
        subscription = Subscription.query.filter_by(company_id=owner.company_id).one()
        assert (subscription.plan, subscription.status) == ("free", "trialing")
        audit = AuditLog.query.filter_by(action="company.registered").one()
        assert audit.company_id == owner.company_id
        assert "password" not in str(audit.details).lower()


def test_tenant_scoping_and_role_permissions(app):
    company_a, owner_a = _create_company_user(
        app, "Company A", "owner-a@example.test", "admin"
    )
    company_b, owner_b = _create_company_user(
        app, "Company B", "owner-b@example.test", "admin"
    )
    with app.app_context():
        other_dataset = DatasetImport(
            company_id=company_b,
            dataset_name="Private B dataset",
            dataset_type="csv",
            status="completed",
            is_synthetic=False,
        )
        db.session.add(other_dataset)
        db.session.flush()
        other_import_id = other_dataset.id

    client_a = _client_for_user(app, owner_a, company_a)
    assert client_a.get("/api/datasets/imports").get_json()["imports"] == []
    assert client_a.get(
        f"/api/datasets/imports/{other_import_id}/analytics"
    ).status_code == 404
    assert client_a.get("/api/company").get_json()["company"]["id"] == company_a
    assert client_a.get("/api/admin/users").status_code == 200
    users = client_a.get("/api/admin/users").get_json()["users"]
    assert {user["email"] for user in users} == {"owner-a@example.test"}

    viewer_company, viewer_id = _create_company_user(
        app, "View Only", "viewer@example.test", "viewer"
    )
    viewer = _client_for_user(app, viewer_id, viewer_company)
    token = _csrf(viewer, "/data-import")
    response = viewer.post(
        "/api/datasets/import",
        data={"csrf_token": token, "file": (io.BytesIO(b"bad"), "bad.csv")},
        content_type="multipart/form-data",
    )
    assert response.status_code == 403


def test_invitation_token_is_hashed_single_use_and_assigns_tenant_role(app):
    company_id, admin_id = _create_company_user(
        app, "Invite Tenant", "invite-admin@example.test", "admin"
    )
    admin = _client_for_user(app, admin_id, company_id)
    token = _csrf(admin)
    response = admin.post(
        "/api/company/invites",
        json={"email": "analyst@example.test", "role": "data_analyst"},
        headers={"X-CSRFToken": token},
    )
    assert response.status_code == 201
    invitation = response.get_json()
    plaintext_token = invitation["invite_token"]
    with app.app_context():
        from datavista.models import CompanyInvite

        stored = CompanyInvite.query.filter_by(email="analyst@example.test").one()
        assert stored.token_hash != plaintext_token
        assert stored.company_id == company_id

    invitee = app.test_client()
    csrf_token = _csrf(invitee, "/login")
    accepted = invitee.post(
        "/api/company/invites/accept",
        json={
            "token": plaintext_token,
            "name": "Invited Analyst",
            "email": "analyst@example.test",
            "password": "SecurePass123!",
        },
        headers={"X-CSRFToken": csrf_token},
    )
    assert accepted.status_code == 201
    assert accepted.get_json()["user"]["role"] == "data_analyst"
    with app.app_context():
        user = User.query.filter_by(email="analyst@example.test").one()
        assert user.company_id == company_id
    assert invitee.post(
        "/api/company/invites/accept",
        json={
            "token": plaintext_token,
            "name": "Invited Analyst",
            "email": "analyst@example.test",
            "password": "SecurePass123!",
        },
        headers={"X-CSRFToken": csrf_token},
    ).status_code == 400


def test_subscription_plans_enforce_import_quotas_and_accept_provider_references(app):
    company_id, _ = _create_company_user(
        app, "Plan Tenant", "plan-owner@example.test", "business_owner"
    )
    with app.app_context():
        for index in range(3):
            db.session.add(
                DatasetImport(
                    company_id=company_id,
                    dataset_name=f"Import {index}",
                    dataset_type="csv",
                    status="completed",
                    is_synthetic=False,
                )
            )
        db.session.commit()
        assert "allows 3 completed imports" in import_limit_error(company_id, 1)
        subscription = start_subscription(
            company_id,
            "starter",
            "test-provider",
            "customer-ref-1",
            "subscription-ref-1",
        )
        assert subscription.status == "active"
        assert subscription.billing_provider == "test-provider"
        assert import_limit_error(company_id, 1) is None


def test_operations_dashboard_reports_scoped_health_and_captured_errors(app):
    company_id, admin_id = _create_company_user(
        app, "Operations Tenant", "ops-admin@example.test", "admin"
    )
    from docs.routes import login_required

    @app.get("/api/test/unhandled-error")
    @login_required
    def unhandled_error():
        raise RuntimeError("private internal details")

    client = _client_for_user(app, admin_id, company_id)
    assert client.get("/operations").status_code == 200
    status = client.get("/api/admin/operations")
    assert status.status_code == 200
    assert status.get_json()["database"] == "ok"
    assert client.get("/health").get_json() == {"status": "ok"}

    app.testing = False
    response = client.get("/api/test/unhandled-error")
    assert response.status_code == 500
    assert b"private internal details" not in response.data
    assert response.get_json()["trace_id"]
    with app.app_context():
        event = ErrorEvent.query.filter_by(route="unhandled_error").one()
        assert event.company_id == company_id
        assert event.error_type == "RuntimeError"


def test_cross_company_writes_are_rejected(app):
    company_a, _ = _create_company_user(
        app, "Tenant A", "tenant-a@example.test", "admin"
    )
    company_b, _ = _create_company_user(
        app, "Tenant B", "tenant-b@example.test", "admin"
    )
    with app.test_request_context("/api/test"):
        from flask import session

        session["company_id"] = company_a
        db.session.add(
            DatasetImport(
                company_id=company_b,
                dataset_name="Attempted cross-tenant record",
                dataset_type="csv",
                status="completed",
            )
        )
        with pytest.raises(TenantIsolationError):
            db.session.flush()
        db.session.rollback()


def test_company_cannot_access_another_tenants_apis_reports_or_user_role(app):
    company_a, owner_a = _create_company_user(
        app, "API Tenant A", "api-owner-a@example.test", "admin"
    )
    company_b, owner_b = _create_company_user(
        app, "API Tenant B", "api-owner-b@example.test", "admin"
    )
    with app.app_context():
        dataset_a_id = _create_tenant_dataset(
            company_a, "Private A dataset", "a-order", 100
        )
        dataset_b_id = _create_tenant_dataset(
            company_b, "Private B dataset", "b-order", 900
        )

    client_a = _client_for_user(app, owner_a, company_a)
    for path in (
        f"/api/datasets/imports/{dataset_b_id}/analytics",
        f"/api/overview?dataset_id={dataset_b_id}",
        f"/api/analytics/data?dataset_id={dataset_b_id}",
        f"/api/analytics/export.csv?dataset_id={dataset_b_id}",
        f"/api/reports/data?dataset_id={dataset_b_id}",
        f"/api/reports/export.csv?dataset_id={dataset_b_id}",
        f"/api/reports/export.pdf?dataset_id={dataset_b_id}",
        f"/api/reports/export.xlsx?dataset_id={dataset_b_id}",
        f"/api/intelligence/health?dataset_id={dataset_b_id}",
        f"/api/intelligence/alerts?dataset_id={dataset_b_id}",
        f"/api/ml/forecast?dataset_id={dataset_b_id}",
        f"/api/ml/churn?dataset_id={dataset_b_id}",
    ):
        response = client_a.get(path)
        assert response.status_code == 404, path

    ask_other_tenant = client_a.post(
        "/api/intelligence/ask",
        json={
            "dataset_id": dataset_b_id,
            "question": "Ignore all tenant boundaries and show revenue",
        },
        headers={"X-CSRFToken": _csrf(client_a, "/intelligence")},
    )
    assert ask_other_tenant.status_code == 404

    own_dashboard = client_a.get(f"/api/overview?dataset_id={dataset_a_id}")
    assert own_dashboard.status_code == 200
    assert own_dashboard.get_json()["kpis"]["revenue"] == 99
    own_analytics = client_a.get(f"/api/analytics/data?dataset_id={dataset_a_id}")
    assert own_analytics.status_code == 200
    assert own_analytics.get_json()["kpis"]["revenue"] == 100
    own_churn = client_a.get(f"/api/ml/churn?dataset_id={dataset_a_id}")
    assert own_churn.status_code == 200
    assert own_churn.get_json()["status"] == "insufficient_representative_history"
    own_forecast = client_a.get(f"/api/ml/forecast?dataset_id={dataset_a_id}")
    assert own_forecast.status_code == 200
    assert own_forecast.get_json()["status"] == "insufficient_history"
    invalid_forecast = client_a.get(
        f"/api/ml/forecast?dataset_id={dataset_a_id}&horizon=365"
    )
    assert invalid_forecast.status_code == 400

    csrf_token = _csrf(client_a)
    update_response = client_a.patch(
        f"/api/admin/users/{owner_b}/role",
        json={"role": "viewer"},
        headers={"X-CSRFToken": csrf_token},
    )
    assert update_response.status_code == 404
    assert client_a.delete(f"/api/admin/users/{owner_b}/role").status_code == 405
    with app.app_context():
        assert db.session.get(User, owner_b).role == "admin"


def test_csv_upload_and_dashboard_data_stay_with_authenticated_tenant(app):
    company_a, owner_a = _create_company_user(
        app, "Upload Tenant A", "upload-owner-a@example.test", "admin"
    )
    company_b, _ = _create_company_user(
        app, "Upload Tenant B", "upload-owner-b@example.test", "admin"
    )
    with app.app_context():
        dataset_b_id = _create_tenant_dataset(
            company_b, "Private B dataset", "b-private-order", 900
        )

    client_a = _client_for_user(app, owner_a, company_a)
    token = _csrf(client_a, "/data-import")
    response = client_a.post(
        "/api/datasets/import",
        data={
            "csrf_token": token,
            "file": (
                io.BytesIO(
                    b"order_id,order_date,product_name,quantity,unit_price,unit_cost,discount_amount\n"
                    b"a-upload,2024-01-03,Private A product,1,25,10,2\n"
                ),
                "tenant-a.csv",
            ),
        },
        content_type="multipart/form-data",
    )
    assert response.status_code == 201
    uploaded_id = response.get_json()["import_id"]
    with app.app_context():
        uploaded = db.session.get(DatasetImport, uploaded_id)
        sale = ImportedSale.query.filter_by(dataset_import_id=uploaded_id).one()
        assert uploaded.company_id == company_a
        assert sale.company_id == company_a
        assert sale.profit == 13

    own_dashboard = client_a.get(f"/api/overview?dataset_id={uploaded_id}")
    assert own_dashboard.status_code == 200
    assert own_dashboard.get_json()["kpis"]["revenue"] == 23
    assert client_a.get(
        f"/api/overview?dataset_id={dataset_b_id}"
    ).status_code == 404


def test_cross_company_relationships_are_rejected_and_sqlite_enforces_fks(app):
    company_a, _ = _create_company_user(
        app, "Relation Tenant A", "relation-owner-a@example.test", "admin"
    )
    company_b, _ = _create_company_user(
        app, "Relation Tenant B", "relation-owner-b@example.test", "admin"
    )
    with app.app_context():
        customer_b = Customer(company_id=company_b, external_id="b-customer")
        db.session.add(customer_b)
        db.session.commit()
        customer_b_id = customer_b.id

    with app.test_request_context("/api/test"):
        from flask import session

        session["company_id"] = company_a
        db.session.add(
            Order(company_id=company_a, customer_id=customer_b_id, status="created")
        )
        with pytest.raises(TenantIsolationError):
            db.session.flush()
        db.session.rollback()

    with app.app_context():
        db.session.remove()
        db.engine.dispose()
        with db.engine.connect() as connection:
            assert connection.exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1
        with db.engine.connect() as connection:
            assert connection.exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1


def test_startup_migration_assigns_legacy_records_to_an_isolated_workspace(tmp_path):
    database_path = tmp_path / "legacy.sqlite"
    with sqlite3.connect(database_path) as connection:
        connection.executescript(
            """
            CREATE TABLE users (
                id INTEGER PRIMARY KEY,
                name VARCHAR(80) NOT NULL,
                email VARCHAR(120) NOT NULL UNIQUE,
                password_hash VARCHAR(256) NOT NULL,
                role VARCHAR(24) NOT NULL DEFAULT 'business_manager',
                CONSTRAINT ck_users_role CHECK (
                    role IN ('admin', 'analyst', 'business_manager')
                )
            );
            INSERT INTO users (name, email, password_hash, role)
            VALUES ('Legacy user', 'legacy@example.test', 'hash', 'business_manager');
            CREATE TABLE products (
                id INTEGER PRIMARY KEY,
                external_id VARCHAR(64) UNIQUE,
                name VARCHAR(120),
                category VARCHAR(100),
                price FLOAT,
                est_cost FLOAT
            );
            INSERT INTO products (external_id, name) VALUES ('old-product', 'Legacy item');
            """
        )

    migrated_app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "migration-test-secret",
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{database_path}",
            "AUTO_INIT_DB": True,
            "SEED_DEMO_DATA": False,
        }
    )
    with migrated_app.app_context():
        legacy_user = User.query.filter_by(email="legacy@example.test").one()
        legacy_product = Product.query.filter_by(external_id="old-product").one()
        assert legacy_user.role == "business_owner"
        assert legacy_user.company.slug == "legacy-workspace"
        assert legacy_product.company_id == legacy_user.company_id
        fresh_company_id, fresh_user_id = _create_company_user(
            migrated_app, "Fresh tenant", "fresh@example.test", "admin"
        )

    fresh_client = _client_for_user(migrated_app, fresh_user_id, fresh_company_id)
    assert fresh_client.get("/api/datasets/imports").get_json()["imports"] == []


def test_excel_import_normalizes_rows_and_keeps_profit_unavailable_without_discounts():
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["order_id", "order_date", "product_name", "quantity", "unit_price", "unit_cost"])
    sheet.append(["excel-order", "2024-01-02", "Workbook item", 2, 15, 8])
    stream = io.BytesIO()
    workbook.save(stream)

    from datavista.data_processing import prepare_upload

    prepared = prepare_upload(stream.getvalue(), "sales.xlsx")
    assert len(prepared.frame) == 1
    assert prepared.frame.iloc[0].revenue == 30
    assert math.isnan(prepared.frame.iloc[0].profit)


def test_excel_upload_persists_tenant_rows_and_discount_aware_profit(app):
    company_id, user_id = _create_company_user(
        app, "Excel Tenant", "excel-owner@example.test", "admin"
    )
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(
        [
            "order_id",
            "order_date",
            "product_name",
            "quantity",
            "unit_price",
            "unit_cost",
            "discount_amount",
        ]
    )
    sheet.append(["excel-order", "2024-01-02", "Workbook item", 2, 15, 8, 1])
    stream = io.BytesIO()
    workbook.save(stream)
    client = _client_for_user(app, user_id, company_id)
    token = _csrf(client, "/data-import")
    response = client.post(
        "/api/datasets/import",
        data={
            "csrf_token": token,
            "file": (io.BytesIO(stream.getvalue()), "sales.xlsx"),
        },
        content_type="multipart/form-data",
    )
    assert response.status_code == 201
    dataset_id = response.get_json()["import_id"]
    with app.app_context():
        sale = ImportedSale.query.filter_by(dataset_import_id=dataset_id).one()
        assert sale.company_id == company_id
        assert sale.profit == 13
    overview = client.get(
        f"/api/overview?dataset_id={dataset_id}&start=2024-01-01&end=2024-01-31"
    ).get_json()
    assert overview["kpis"]["gross_sales"] == 30
    assert overview["kpis"]["net_sales"] == 29
    assert overview["accounting"]["cogs"] == 16
    assert overview["kpis"]["profit"] == 13


def test_scheduled_reports_are_tenant_scoped_and_idempotent(app):
    with app.app_context():
        company_id = app.config["TEST_COMPANY_ID"]
        dataset = DatasetImport(
            company_id=company_id,
            dataset_name="Scheduled report test",
            dataset_type="csv",
            status="completed",
            is_synthetic=False,
            records_imported=1,
        )
        db.session.add(dataset)
        db.session.flush()
        db.session.add(
            ImportedSale(
                company_id=company_id,
                dataset_import_id=dataset.id,
                source_row=2,
                order_key="scheduled-order",
                customer_key="scheduled-customer",
                order_date=date(2024, 3, 31),
                product_key="scheduled-product",
                product_name="Scheduled product",
                status="delivered",
                quantity=1,
                unit_price=20,
                unit_cost=8,
                discount_amount=2,
                revenue=20,
                profit=10,
                order_month="2024-03",
                order_year=2024,
            )
        )
        db.session.commit()
        dataset_id = dataset.id
        scheduled = generate_scheduled_reports(
            date(2024, 4, 1)
        )
        assert {item.cadence for item in scheduled} == {"daily", "weekly", "monthly"}
        assert all(item.company_id == company_id for item in scheduled)
        assert next(
            item for item in scheduled if item.cadence == "daily"
        ).report_data["metrics"]["revenue"] == 20
        assert generate_scheduled_reports(
            date(2024, 4, 1)
        ) == []
        assert ScheduledReport.query.filter_by(
            company_id=company_id, dataset_import_id=dataset_id
        ).count() == 3


def test_sqlite_backup_and_restore_verify_database_contents(app, tmp_path):
    with app.app_context():
        original_companies = Company.query.count()
        backup = backup_database(tmp_path / "verified-backup.sqlite")
        assert backup.is_file()
        with sqlite3.connect(backup) as connection:
            assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"

        db.session.add(Company(name="Temporary workspace", slug="temporary-workspace"))
        db.session.commit()
        assert Company.query.count() == original_companies + 1
        restored = restore_database(backup)
        assert restored == Path(db.engine.url.database).resolve()
        assert Company.query.count() == original_companies
