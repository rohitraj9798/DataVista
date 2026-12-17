import hashlib
import sqlite3
from datetime import date

import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

from datavista import create_app
from datavista.extensions import db
from datavista.models import Company, Customer, Order, OrderItem, Product, Seller, User
from scripts.db_backup import _verify_sqlite
from datavista.schema_migrations import upgrade_tenant_schema
from scripts.tenant_integrity import audit_sqlite_database


def test_backup_verification_checks_integrity_and_foreign_keys(tmp_path):
    valid_path = tmp_path / "valid.sqlite"
    with sqlite3.connect(valid_path) as connection:
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("CREATE TABLE parent (id INTEGER PRIMARY KEY)")
        connection.execute(
            "CREATE TABLE child (parent_id INTEGER REFERENCES parent(id))"
        )
        connection.execute("INSERT INTO parent (id) VALUES (1)")
        connection.execute("INSERT INTO child (parent_id) VALUES (1)")

    _verify_sqlite(valid_path)

    invalid_fk_path = tmp_path / "invalid-fk.sqlite"
    with sqlite3.connect(invalid_fk_path) as connection:
        connection.execute("PRAGMA foreign_keys=OFF")
        connection.execute("CREATE TABLE parent (id INTEGER PRIMARY KEY)")
        connection.execute(
            "CREATE TABLE child (parent_id INTEGER REFERENCES parent(id))"
        )
        connection.execute("INSERT INTO child (parent_id) VALUES (999)")

    with pytest.raises(RuntimeError, match="foreign key check failed"):
        _verify_sqlite(invalid_fk_path)


def test_backup_verification_rejects_unreadable_or_corrupt_database(tmp_path):
    corrupt_path = tmp_path / "corrupt.sqlite"
    corrupt_path.write_bytes(b"not a sqlite database")

    with pytest.raises(RuntimeError, match="verification failed"):
        _verify_sqlite(corrupt_path)


def test_backup_verification_rejects_integrity_check_failure(monkeypatch, tmp_path):
    class Result:
        def __init__(self, rows):
            self.rows = rows

        def fetchall(self):
            return self.rows

    class Connection:
        def execute(self, statement):
            if statement == "PRAGMA integrity_check":
                return Result([("database disk image is malformed",)])
            return Result([])

        def close(self):
            pass

    monkeypatch.setattr(sqlite3, "connect", lambda *args, **kwargs: Connection())

    fake_backup = tmp_path / "fake.sqlite"
    fake_backup.write_bytes(b"fake sqlite fixture")
    with pytest.raises(RuntimeError, match="integrity check failed"):
        _verify_sqlite(fake_backup)


def test_read_only_diagnostics_detect_null_orphan_and_cross_tenant_rows(tmp_path):
    database_path = tmp_path / "tenant-integrity.sqlite"
    with sqlite3.connect(database_path) as connection:
        connection.executescript(
            """
            CREATE TABLE companies (id INTEGER PRIMARY KEY, slug TEXT UNIQUE);
            CREATE TABLE customers (id INTEGER PRIMARY KEY, company_id INTEGER);
            CREATE TABLE orders (
                id INTEGER PRIMARY KEY,
                company_id INTEGER,
                customer_id INTEGER
            );
            INSERT INTO companies (id, slug) VALUES
                (1, 'company-a'),
                (2, 'company-b');
            INSERT INTO customers (id, company_id) VALUES
                (10, 2),
                (11, 1);
            INSERT INTO orders (id, company_id, customer_id) VALUES
                (100, 1, 10),
                (101, NULL, 11),
                (102, 1, 999);
            """
        )

    before_hash = hashlib.sha256(database_path.read_bytes()).digest()
    report = audit_sqlite_database(database_path)
    after_hash = hashlib.sha256(database_path.read_bytes()).digest()

    assert report["null_company_counts"]["orders"] == 1
    assert report["orphan_relationship_counts"]["orders.customer_id->customers.id"] == 1
    assert (
        report["cross_tenant_relationship_counts"]["orders.customer_id->customers.id"]
        == 1
    )
    assert report["ownership_preflight_passed"] is False
    assert report["missing_tenant_tables"]
    assert (
        "orders.customer_id->customers.id"
        in report["missing_composite_tenant_foreign_keys"]
    )
    assert before_hash == after_hash


def _app_for_database(database_path, *, initialize=True):
    return create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "tenant-integrity-test-secret",
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{database_path}",
            "AUTO_INIT_DB": initialize,
            "SEED_DEMO_DATA": False,
        }
    )


def test_direct_writes_reject_null_ownership_and_cross_tenant_relations(tmp_path):
    app = _app_for_database(tmp_path / "direct-constraints.sqlite")
    with app.app_context():
        company_a = Company(name="A", slug="direct-company-a")
        company_b = Company(name="B", slug="direct-company-b")
        db.session.add_all([company_a, company_b])
        db.session.flush()
        customer_b = Customer(
            company_id=company_b.id, external_id="direct-customer-b"
        )
        product_a = Product(
            company_id=company_a.id, external_id="direct-product-a"
        )
        product_b = Product(
            company_id=company_b.id, external_id="direct-product-b"
        )
        seller_b = Seller(
            company_id=company_b.id, external_id="direct-seller-b"
        )
        db.session.add_all([customer_b, product_a, product_b, seller_b])
        db.session.commit()

        with pytest.raises(IntegrityError):
            db.session.execute(
                Product.__table__.insert().values(company_id=None, name="No tenant")
            )
            db.session.commit()
        db.session.rollback()

        with pytest.raises(IntegrityError):
            db.session.execute(
                Order.__table__.insert().values(
                    company_id=company_a.id,
                    customer_id=customer_b.id,
                    status="invalid-cross-tenant",
                )
            )
            db.session.commit()
        db.session.rollback()

        customer_a = Customer(
            company_id=company_a.id, external_id="direct-customer-a"
        )
        db.session.add(customer_a)
        db.session.commit()
        db.session.execute(
            Order.__table__.insert().values(
                company_id=company_a.id,
                customer_id=customer_a.id,
                status="valid-same-tenant",
            )
        )
        db.session.commit()
        order_a = Order.query.filter_by(status="valid-same-tenant").one()

        with pytest.raises(IntegrityError):
            db.session.execute(
                OrderItem.__table__.insert().values(
                    company_id=company_a.id,
                    order_id=order_a.id,
                    product_id=product_b.id,
                    seller_id=seller_b.id,
                    item_number=1,
                    qty=1,
                )
            )
            db.session.commit()
        db.session.rollback()

        db.session.execute(
            OrderItem.__table__.insert().values(
                company_id=company_a.id,
                order_id=order_a.id,
                product_id=product_a.id,
                item_number=1,
                qty=1,
            )
        )
        db.session.commit()
        assert OrderItem.query.filter_by(order_id=order_a.id).count() == 1


def test_legacy_user_copy_preserves_source_table_and_account_rows(tmp_path):
    database_path = tmp_path / "legacy-user.sqlite"
    with sqlite3.connect(database_path) as connection:
        connection.executescript(
            """
            CREATE TABLE user (
                id INTEGER PRIMARY KEY,
                name VARCHAR(80) NOT NULL,
                email VARCHAR(120) NOT NULL UNIQUE,
                password_hash VARCHAR(256) NOT NULL
            );
            INSERT INTO user (id, name, email, password_hash)
            VALUES (17, 'Legacy account', 'legacy-copy@example.test', 'hash');
            """
        )

    app = _app_for_database(database_path)
    with app.app_context():
        legacy = User.query.filter_by(email="legacy-copy@example.test").one()
        assert legacy.company.slug == "legacy-workspace"
        assert db.session.execute(text('SELECT COUNT(*) FROM "user"')).scalar_one() == 1
        assert db.session.execute(text("SELECT COUNT(*) FROM users")).scalar_one() == 1
        assert db.session.execute(
            text(
                "SELECT COUNT(*) FROM schema_migrations "
                "WHERE revision='20261215_tenant_integrity_constraints'"
            )
        ).scalar_one() == 1


def test_ambiguous_legacy_ownership_fails_without_modifying_database(tmp_path):
    database_path = tmp_path / "ambiguous-legacy.sqlite"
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
            INSERT INTO companies (id, name, slug) VALUES
                (1, 'A', 'company-a'),
                (2, 'B', 'company-b');
            CREATE TABLE products (
                id INTEGER PRIMARY KEY,
                external_id VARCHAR(64) UNIQUE,
                name VARCHAR(120),
                category VARCHAR(100),
                price FLOAT,
                est_cost FLOAT
            );
            INSERT INTO products (id, external_id, name) VALUES
                (4, 'ambiguous-product', 'Unassigned product');
            """
        )
    before_hash = hashlib.sha256(database_path.read_bytes()).digest()
    engine = create_engine(f"sqlite:///{database_path}")
    try:
        with pytest.raises(RuntimeError, match="ownership is ambiguous"):
            upgrade_tenant_schema(engine)
    finally:
        engine.dispose()

    assert hashlib.sha256(database_path.read_bytes()).digest() == before_hash
    with sqlite3.connect(f"file:{database_path}?mode=ro", uri=True) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM products WHERE external_id='ambiguous-product'"
        ).fetchone()[0] == 1
        assert connection.execute(
            "SELECT COUNT(*) FROM sqlite_master "
            "WHERE type='table' AND name='schema_migrations'"
        ).fetchone()[0] == 0


def test_migration_preserves_indexes_triggers_and_restorable_backup(tmp_path):
    database_path = tmp_path / "preservation.sqlite"
    app = _app_for_database(database_path, initialize=False)
    with app.app_context():
        db.create_all()
        with db.engine.begin() as connection:
            connection.exec_driver_sql(
                "CREATE UNIQUE INDEX ux_custom_orders_company_status_date "
                "ON orders (company_id, status, order_date)"
            )
            connection.exec_driver_sql(
                """
                CREATE TRIGGER trg_custom_order_audit AFTER INSERT ON orders
                BEGIN
                    INSERT INTO audit_logs
                        (company_id, action, resource_type, resource_id, created_at)
                    VALUES
                        (NEW.company_id, 'test-insert', 'order',
                         CAST(NEW.id AS TEXT), CURRENT_TIMESTAMP);
                END
                """
            )
        company = Company(name="Preservation", slug="preservation-company")
        db.session.add(company)
        db.session.flush()
        customer = Customer(company_id=company.id, external_id="preserved-customer")
        db.session.add(customer)
        db.session.flush()
        order = Order(
            company_id=company.id,
            customer_id=customer.id,
            status="before-migration",
            order_date=date(2024, 1, 1),
        )
        db.session.add(order)
        db.session.commit()

        from scripts.db_backup import backup_database, restore_database

        backup = tmp_path / "untouched-pre-migration.sqlite"
        backup_database(backup)
        backup_hash = hashlib.sha256(backup.read_bytes()).digest()
        original_order_count = Order.query.count()
        original_audit_count = db.session.execute(
            text("SELECT COUNT(*) FROM audit_logs")
        ).scalar_one()

        upgrade_tenant_schema(db.engine)
        assert Order.query.count() == original_order_count
        assert db.session.execute(
            text("SELECT COUNT(*) FROM audit_logs")
        ).scalar_one() == original_audit_count
        assert db.session.execute(
            text(
                "SELECT COUNT(*) FROM schema_migrations "
                "WHERE revision='20261215_tenant_integrity_constraints'"
            )
        ).scalar_one() == 1

        indexes = inspect(db.engine).get_indexes("orders")
        assert any(
            index["name"] == "ux_custom_orders_company_status_date"
            for index in indexes
        )
        with db.engine.connect() as connection:
            triggers = connection.exec_driver_sql(
                "SELECT name FROM sqlite_master "
                "WHERE type='trigger' AND tbl_name='orders'"
            ).scalars().all()
            assert "trg_custom_order_audit" in triggers
            assert connection.exec_driver_sql(
                "PRAGMA foreign_keys"
            ).scalar_one() == 1
            item_uniques = connection.exec_driver_sql(
                "PRAGMA index_list('order_items')"
            ).fetchall()
            assert any(
                index[2]
                and [
                    row[2]
                    for row in connection.exec_driver_sql(
                        f"PRAGMA index_info('{index[1]}')"
                    )
                ]
                == ["order_id", "item_number"]
                for index in item_uniques
            )

        db.session.execute(
            Order.__table__.insert().values(
                company_id=company.id,
                customer_id=customer.id,
                status="after-migration",
                order_date=date(2024, 1, 1),
            )
        )
        db.session.commit()
        assert db.session.execute(
            text("SELECT COUNT(*) FROM audit_logs WHERE action='test-insert'")
        ).scalar_one() == original_audit_count + 1

        with pytest.raises(IntegrityError):
            db.session.execute(
                Order.__table__.insert().values(
                    company_id=company.id,
                    customer_id=customer.id,
                    status="after-migration",
                    order_date=date(2024, 1, 1),
                )
            )
            db.session.commit()
        db.session.rollback()

        upgrade_tenant_schema(db.engine)
        assert db.session.execute(
            text(
                "SELECT COUNT(*) FROM schema_migrations "
                "WHERE revision='20261215_tenant_integrity_constraints'"
            )
        ).scalar_one() == 1
        assert hashlib.sha256(backup.read_bytes()).digest() == backup_hash

        db.session.add(Company(name="Post-migration", slug="post-migration-company"))
        db.session.commit()
        restored = restore_database(backup)
        assert restored == database_path.resolve()
        assert hashlib.sha256(backup.read_bytes()).digest() == backup_hash
        assert db.session.execute(
            text("SELECT COUNT(*) FROM companies")
        ).scalar_one() == 1


def test_auth_rate_limits_initializes_as_global_table(tmp_path):
    app = _app_for_database(tmp_path / "auth-rate-limit.sqlite")
    with app.app_context():
        inspector = inspect(db.engine)
        assert "auth_rate_limits" in inspector.get_table_names()
        assert "company_id" not in {
            column["name"] for column in inspector.get_columns("auth_rate_limits")
        }
