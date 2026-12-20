import csv
import sqlite3
from datetime import date, datetime

import pytest
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError

from datavista import create_app
from datavista.database import initialize_database
from datavista.dataset_importer import import_olist_dataset
from datavista.extensions import db
from datavista.models import (
    Company,
    Customer,
    DatasetImport,
    ImportedSale,
    Order,
    OrderItem,
    Payment,
    Product,
    Review,
    Seller,
    User,
)


@pytest.fixture
def app():
    return create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test-key",
            "SQLALCHEMY_DATABASE_URI": "sqlite://",
            "AUTO_INIT_DB": True,
            "SEED_DEMO_DATA": False,
        }
    )


def test_database_schema_has_all_entities_and_foreign_keys(app):
    with app.app_context():
        inspector = inspect(db.engine)
        assert {
            "companies",
            "users",
            "customers",
            "orders",
            "order_items",
            "products",
            "payments",
            "reviews",
            "sellers",
            "dataset_imports",
        }.issubset(inspector.get_table_names())
        email_index_sql = db.session.execute(
            text(
                "SELECT sql FROM sqlite_master "
                "WHERE type='index' AND name='ix_users_email'"
            )
        ).scalar_one_or_none()
        assert email_index_sql is not None
        assert "UNIQUE" in email_index_sql.upper()
        assert "lower(trim(email))" in email_index_sql.lower()
        company = Company(name="Unique Email Tenant", slug="unique-email-tenant")
        db.session.add(company)
        db.session.flush()
        db.session.add(
            User(
                name="First",
                email="CaseSensitive@example.test",
                password_hash="hash",
                company_id=company.id,
            )
        )
        db.session.commit()
        db.session.add(
            User(
                name="Second",
                email="casesensitive@example.test",
                password_hash="hash",
                company_id=company.id,
            )
        )
        with pytest.raises(IntegrityError):
            db.session.commit()
        db.session.rollback()
        assert {
            fk["referred_table"] for fk in inspector.get_foreign_keys("orders")
        } == {"customers", "companies"}
        assert {fk["referred_table"] for fk in inspector.get_foreign_keys("order_items")} == {
            "orders",
            "products",
            "sellers",
            "companies",
        }
        assert {
            fk["referred_table"] for fk in inspector.get_foreign_keys("payments")
        } == {"orders", "companies"}
        assert {
            fk["referred_table"] for fk in inspector.get_foreign_keys("reviews")
        } == {"orders", "companies"}


def test_initialize_database_preflights_legacy_user_duplicates_before_copy(tmp_path):
    database_path = tmp_path / "legacy-user-startup.sqlite"
    with sqlite3.connect(database_path) as connection:
        connection.executescript(
            """
            CREATE TABLE companies (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                slug TEXT NOT NULL UNIQUE,
                is_active BOOLEAN NOT NULL DEFAULT 1,
                created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            INSERT INTO companies (id, name, slug)
            VALUES (1, 'Legacy Workspace', 'legacy-workspace');
            CREATE TABLE users (
                id INTEGER PRIMARY KEY,
                name VARCHAR(80) NOT NULL,
                email VARCHAR(120) NOT NULL,
                password_hash VARCHAR(256) NOT NULL
            );
            CREATE TABLE user (
                id INTEGER PRIMARY KEY,
                name VARCHAR(80) NOT NULL,
                email VARCHAR(120) NOT NULL,
                password_hash VARCHAR(256) NOT NULL
            );
            INSERT INTO user (id, name, email, password_hash)
            VALUES (17, 'First', 'Legacy@Example.test', 'hash-1');
            INSERT INTO user (id, name, email, password_hash)
            VALUES (18, 'Second', 'legacy@example.test', 'hash-2');
            """
        )
        before_schema = connection.execute(
            "SELECT name, sql FROM sqlite_master "
            "WHERE type='table' AND name IN ('users', 'user') ORDER BY name"
        ).fetchall()
        before_legacy_users = connection.execute(
            'SELECT id, name, email, password_hash FROM "user" ORDER BY id'
        ).fetchall()

    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test-key",
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{database_path}",
            "AUTO_INIT_DB": False,
            "SEED_DEMO_DATA": False,
        }
    )
    with app.app_context():
        with pytest.raises(RuntimeError, match="duplicate normalized email"):
            initialize_database()

    with sqlite3.connect(database_path) as connection:
        after_schema = connection.execute(
            "SELECT name, sql FROM sqlite_master "
            "WHERE type='table' AND name IN ('users', 'user') ORDER BY name"
        ).fetchall()
        assert connection.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0
        after_legacy_users = connection.execute(
            'SELECT id, name, email, password_hash FROM "user" ORDER BY id'
        ).fetchall()

    assert after_schema == before_schema
    assert after_legacy_users == before_legacy_users


def test_database_relationships_and_foreign_key_enforcement(app):
    with app.app_context():
        customer = Customer(external_id="customer-1", region="South")
        seller = Seller(external_id="seller-1")
        product = Product(external_id="product-1", name="Item", price=12.5)
        order = Order(external_id="order-1", customer=customer, status="delivered")
        order.items.append(
            OrderItem(product=product, seller=seller, item_number=1, qty=2, price=12.5)
        )
        order.payments.append(Payment(sequence=1, payment_type="credit_card", value=25.0))
        order.reviews.append(Review(external_id="review-1", score=5))
        db.session.add_all([customer, seller, product, order])
        db.session.commit()

        loaded = Order.query.filter_by(external_id="order-1").one()
        assert loaded.customer.external_id == "customer-1"
        assert loaded.items[0].product.name == "Item"
        assert loaded.items[0].seller.external_id == "seller-1"
        assert loaded.payments[0].value == 25.0
        assert loaded.reviews[0].score == 5

        db.session.add(OrderItem(order_id=999999, qty=1))
        with pytest.raises(IntegrityError):
            db.session.commit()
        db.session.rollback()


def _write_csv(directory, filename, rows):
    path = directory / filename
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)


def test_olist_import_inserts_related_records_and_provenance(app, tmp_path):
    _write_csv(
        tmp_path,
        "olist_customers_dataset.csv",
        [
            {
                "customer_id": "c1",
                "customer_unique_id": "unique-c1",
                "customer_zip_code_prefix": "01000",
                "customer_city": "Sao Paulo",
                "customer_state": "SP",
            }
        ],
    )
    _write_csv(
        tmp_path,
        "olist_products_dataset.csv",
        [{"product_id": "p1", "product_category_name": "books"}],
    )
    _write_csv(
        tmp_path,
        "olist_sellers_dataset.csv",
        [
            {
                "seller_id": "s1",
                "seller_zip_code_prefix": "02000",
                "seller_city": "Sao Paulo",
                "seller_state": "SP",
            }
        ],
    )
    _write_csv(
        tmp_path,
        "olist_orders_dataset.csv",
        [
            {
                "order_id": "o1",
                "customer_id": "c1",
                "order_status": "delivered",
                "order_purchase_timestamp": "2018-01-02 10:00:00",
                "order_approved_at": "2018-01-02 11:00:00",
                "order_delivered_carrier_date": "2018-01-03 10:00:00",
                "order_delivered_customer_date": "2018-01-04 10:00:00",
                "order_estimated_delivery_date": "2018-01-10 00:00:00",
            }
        ],
    )
    _write_csv(
        tmp_path,
        "olist_order_items_dataset.csv",
        [
            {
                "order_id": "o1",
                "order_item_id": "1",
                "product_id": "p1",
                "seller_id": "s1",
                "price": "25.50",
                "freight_value": "4.00",
            }
        ],
    )
    _write_csv(
        tmp_path,
        "olist_order_payments_dataset.csv",
        [
            {
                "order_id": "o1",
                "payment_sequential": "1",
                "payment_type": "credit_card",
                "payment_installments": "1",
                "payment_value": "29.50",
            }
        ],
    )
    _write_csv(
        tmp_path,
        "olist_order_reviews_dataset.csv",
        [
            {
                "review_id": "r1",
                "order_id": "o1",
                "review_score": "5",
                "review_comment_title": "Great",
                "review_comment_message": "Arrived as expected",
                "review_creation_date": "2018-01-05 00:00:00",
                "review_answer_timestamp": "2018-01-06 00:00:00",
            }
        ],
    )

    with app.app_context():
        counts = import_olist_dataset(tmp_path)
        assert counts == {
            "customers": 1,
            "products": 1,
            "sellers": 1,
            "orders": 1,
            "order_items": 1,
            "payments": 1,
            "reviews": 1,
        }
        loaded = Order.query.filter_by(external_id="1:o1").one()
        assert loaded.order_date.isoformat() == "2018-01-02"
        assert loaded.customer.region == "Southeast"
        assert loaded.items[0].product.category == "books"
        assert loaded.items[0].seller.external_id == "1:s1"
        assert loaded.payments[0].value == 29.5
        assert loaded.reviews[0].message == "Arrived as expected"
        provenance = DatasetImport.query.one()
        assert provenance.is_synthetic is False
        assert provenance.records_imported == 7
        provenance_id = provenance.id

        user = User(
            name="Dataset test",
            email="dataset-test@example.com",
            password_hash="test-hash",
        )
        db.session.add(user)
        db.session.commit()
        client = app.test_client()
        with client.session_transaction() as test_session:
            test_session["uid"] = user.id
        dashboard = client.get("/dashboard")
        assert dashboard.status_code == 200
        assert b'data-ready="true"' in dashboard.data
        assert b'value="2018-01-02"' in dashboard.data
        response = client.get(
            f"/api/overview?dataset_id={provenance_id}"
            "&start=2018-01-01&end=2018-12-31"
        )
        overview = response.get_json()
        assert response.status_code == 200
        assert overview["kpis"]["revenue"] == 25.5
        assert overview["kpis"]["profit"] is None
        assert overview["monthly"]["profit"] is None
        assert overview["recent_orders"][0]["id"] == "o1"
        invalid_range = client.get(
            f"/api/overview?dataset_id={provenance_id}"
            "&start=2018-12-31&end=2018-01-01"
        )
        assert invalid_range.status_code == 400
        second_company = Company(
            name="Second Olist Workspace",
            slug="second-olist-workspace",
        )
        db.session.add(second_company)
        db.session.commit()
        second_company_id = second_company.id
        second_user = User(
            name="Second tenant",
            email="second-olist-user@example.test",
            password_hash="test-hash",
            company_id=second_company_id,
        )
        db.session.add(second_user)
        db.session.commit()
        second_user_id = second_user.id
        assert import_olist_dataset(tmp_path, company_id=second_company_id)["orders"] == 1

    second_client = app.test_client()
    with second_client.session_transaction() as browser_session:
        browser_session["uid"] = second_user_id
        browser_session["company_id"] = second_company_id
    second_imports = second_client.get("/api/datasets/imports").get_json()["imports"]
    assert len(second_imports) == 1
    first_imports = client.get("/api/datasets/imports").get_json()["imports"]
    assert len(first_imports) == 1
    assert first_imports[0]["id"] == provenance_id
    assert first_imports[0]["records_imported"] == 7


def test_synthetic_fallback_is_marked_as_synthetic():
    demo_app = create_app(
        {
            "TESTING": True,
            "SQLALCHEMY_DATABASE_URI": "sqlite://",
            "AUTO_INIT_DB": True,
            "SEED_DEMO_DATA": True,
        }
    )
    with demo_app.app_context():
        provenance = DatasetImport.query.one()
        assert provenance.is_synthetic is True
        assert Order.query.count() == 12
        assert Product.query.one().name == "Synthetic Demo Product"


def test_demo_seeding_can_be_disabled_from_environment(monkeypatch, tmp_path):
    monkeypatch.setenv("SEED_DEMO_DATA", "false")
    demo_free_app = create_app(
        {
            "TESTING": True,
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 'no-demo.db'}",
            "AUTO_INIT_DB": True,
        }
    )
    with demo_free_app.app_context():
        assert Product.query.count() == 0
        assert DatasetImport.query.count() == 0


def test_empty_dashboard_does_not_leave_product_table_loading(app):
    with app.app_context():
        user = User(
            name="Empty Workspace User",
            email="empty-workspace@example.test",
            password_hash="not-used",
            company_id=app.config["TEST_COMPANY_ID"],
        )
        db.session.add(user)
        db.session.commit()
        user_id = user.id

    client = app.test_client()
    with client.session_transaction() as browser_session:
        browser_session["uid"] = user_id

    response = client.get("/dashboard")

    assert response.status_code == 200
    assert b'data-ready="false"' in response.data
    assert b'<tbody id="top-products"><tr class="empty-row"><td colspan="5"><strong>Connect a verified dataset</strong></td></tr></tbody>' in response.data
    assert b"Loading products" not in response.data


def test_demo_seed_does_not_override_real_csv_dataset_on_dashboard(app):
    with app.app_context():
        real_dataset = DatasetImport(
            dataset_name="Real CSV dataset",
            dataset_type="csv",
            status="completed",
            is_synthetic=False,
            imported_at=datetime(2026, 1, 1),
            records_imported=1,
        )
        db.session.add(real_dataset)
        db.session.flush()
        db.session.add(
            ImportedSale(
                dataset_import_id=real_dataset.id,
                source_row=2,
                order_key="real-order",
                customer_key="real-customer",
                order_date=date(2025, 1, 1),
                product_key="real-product",
                product_name="Real product",
                status="delivered",
                quantity=1,
                unit_price=10,
                revenue=10,
                order_month="2025-01",
                order_year=2025,
            )
        )
        db.session.commit()
        initialize_database(seed_demo=True)
        db.session.add(
            DatasetImport(
                dataset_name="Newer synthetic dataset",
                dataset_type="synthetic",
                status="completed",
                is_synthetic=True,
                imported_at=datetime(2026, 1, 2),
            )
        )
        user = User(name="QA User", email="qa-user@example.test", password_hash="hash")
        db.session.add(user)
        db.session.commit()
        user_id = user.id

    client = app.test_client()
    with client.session_transaction() as browser_session:
        browser_session["uid"] = user_id
    response = client.get("/dashboard")

    assert response.status_code == 200
    assert b'data-ready="true"' in response.data
    assert b"Real CSV dataset" in response.data
    assert b"Synthetic demo data is hidden" not in response.data
    with app.app_context():
        assert Product.query.count() == 0
