import hashlib
import sqlite3
from datetime import date

import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

import datavista.schema_migrations as schema_migrations
from datavista import create_app
from datavista.database import initialize_database
from datavista.extensions import db
from datavista.models import Company, Customer, Order, OrderItem, Product, Seller, User
from scripts.db_backup import _verify_sqlite
from datavista.schema_migrations import (
    prepare_legacy_user_reconciliation,
    upgrade_tenant_schema,
)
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
        assert legacy.id == 17
        assert legacy.company.slug == "legacy-workspace"
        assert legacy.password_hash == "hash"
        assert db.session.execute(text('SELECT COUNT(*) FROM "user"')).scalar_one() == 1
        assert db.session.execute(text("SELECT COUNT(*) FROM users")).scalar_one() == 1
        assert db.session.execute(
            text(
                "SELECT COUNT(*) FROM schema_migrations "
                "WHERE revision='20261215_tenant_integrity_constraints'"
            )
        ).scalar_one() == 1
        mapping_before = tuple(
            db.session.execute(
                text(
                    "SELECT source_table, source_user_id, target_user_id, "
                    "resolution_state FROM legacy_user_reconciliation"
                )
            ).one()
        )
        assert db.session.execute(
            text(
                "SELECT COUNT(*) FROM schema_migrations "
                "WHERE revision='20261221_0006_legacy_user_reconciliation'"
            )
        ).scalar_one() == 1
        source_before = tuple(
            db.session.execute(
                text('SELECT id, name, email, password_hash FROM "user"')
            ).one()
        )
        second_company = Company(
            name="Reassigned workspace", slug="reassigned-workspace"
        )
        db.session.add(second_company)
        db.session.flush()
        second_company_id = second_company.id
        db.session.execute(
            text(
                "UPDATE users SET name='Changed active account', "
                "email='changed-active@example.test', password_hash='new-hash', "
                "role='viewer', is_active=0, company_id=:company_id WHERE id=17"
            ),
            {"company_id": second_company_id},
        )
        db.session.commit()
        db.session.remove()

        initialize_database()

        active = tuple(
            db.session.execute(
                text(
                    "SELECT id, name, email, password_hash, role, is_active, "
                    "company_id FROM users WHERE id=17"
                )
            ).one()
        )
        assert active == (
            17,
            "Changed active account",
            "changed-active@example.test",
            "new-hash",
            "viewer",
            0,
            second_company_id,
        )
        assert tuple(
            db.session.execute(
                text(
                    "SELECT source_table, source_user_id, target_user_id, "
                    "resolution_state FROM legacy_user_reconciliation"
                )
            ).one()
        ) == mapping_before
        assert db.session.execute(
            text(
                "SELECT COUNT(*) FROM schema_migrations "
                "WHERE revision='20261221_0006_legacy_user_reconciliation'"
            )
        ).scalar_one() == 1
        assert db.session.execute(text("SELECT COUNT(*) FROM users")).scalar_one() == 1
        assert tuple(
            db.session.execute(
                text('SELECT id, name, email, password_hash FROM "user"')
            ).one()
        ) == source_before
        assert not db.session.execute(text("PRAGMA foreign_key_check")).fetchall()
        assert any(
            foreign_key["referred_table"] == "users"
            for foreign_key in inspect(db.engine).get_foreign_keys(
                "legacy_user_reconciliation"
            )
        )
        with db.engine.connect() as connection:
            assert connection.exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1
            with pytest.raises(IntegrityError):
                connection.execute(text("DELETE FROM users WHERE id=17"))
            connection.rollback()

        connection = sqlite3.connect(database_path)
        try:
            with pytest.raises(sqlite3.IntegrityError):
                connection.execute(
                    "INSERT INTO legacy_user_reconciliation "
                    "(source_table, source_user_id, target_user_id, "
                    "resolution_state, migration_revision) "
                    "VALUES ('user', 17, 18, 'manually_reconciled', 'test')"
                )
            connection.rollback()
            with pytest.raises(sqlite3.IntegrityError):
                connection.execute(
                    "INSERT INTO legacy_user_reconciliation "
                    "(source_table, source_user_id, target_user_id, "
                    "resolution_state, migration_revision) "
                    "VALUES ('user', 18, 17, 'manually_reconciled', 'test')"
                )
            connection.rollback()
        finally:
            connection.close()


def test_populated_users_with_empty_legacy_table_initializes_without_copy(tmp_path):
    database_path = tmp_path / "empty-legacy-user.sqlite"
    app = _app_for_database(database_path)
    with app.app_context():
        company = Company(name="Active workspace", slug="active-workspace")
        db.session.add(company)
        db.session.flush()
        user = User(
            name="Active user",
            email="active-user@example.test",
            password_hash="active-hash",
            company_id=company.id,
        )
        db.session.add(user)
        db.session.commit()
        user_id = user.id
        db.session.remove()
        with sqlite3.connect(database_path) as connection:
            connection.execute(
                'CREATE TABLE "user" (id INTEGER PRIMARY KEY)'
            )

        initialize_database()

        assert db.session.execute(
            text("SELECT COUNT(*) FROM users WHERE id=:id"),
            {"id": user_id},
        ).scalar_one() == 1
        assert db.session.execute(
            text("SELECT COUNT(*) FROM legacy_user_reconciliation")
        ).scalar_one() == 0


@pytest.mark.parametrize(
    (
        "active_id",
        "active_email",
        "legacy_id",
        "legacy_email",
        "id_conflicts",
        "email_conflicts",
    ),
    [
        (1, "active@example.test", 2, "legacy@example.test", 0, 0),
        (1, "active@example.test", 1, "legacy@example.test", 1, 0),
        (1, "active@example.test", 2, "ACTIVE@example.test", 0, 1),
        (1, "active@example.test", 1, "ACTIVE@example.test", 1, 1),
    ],
)
def test_unmapped_mixed_legacy_users_fail_without_database_changes(
    tmp_path,
    active_id,
    active_email,
    legacy_id,
    legacy_email,
    id_conflicts,
    email_conflicts,
):
    database_path = tmp_path / f"mixed-users-{active_id}-{legacy_id}.sqlite"
    with sqlite3.connect(database_path) as connection:
        connection.executescript(
            """
            CREATE TABLE users (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                email TEXT NOT NULL,
                password_hash TEXT NOT NULL
            );
            CREATE TABLE user (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                email TEXT NOT NULL,
                password_hash TEXT NOT NULL
            );
            """
        )
        connection.execute(
            "INSERT INTO users VALUES (?, 'Active', ?, 'active-hash')",
            (active_id, active_email),
        )
        connection.execute(
            'INSERT INTO "user" VALUES (?, \'Legacy\', ?, \'legacy-hash\')',
            (legacy_id, legacy_email),
        )
        connection.commit()
        before_schema = connection.execute(
            "SELECT type, name, tbl_name, sql FROM sqlite_master "
            "ORDER BY type, name"
        ).fetchall()
        before_active = connection.execute(
            "SELECT id, name, email, password_hash FROM users"
        ).fetchall()
        before_legacy = connection.execute(
            'SELECT id, name, email, password_hash FROM "user"'
        ).fetchall()

    app = _app_for_database(database_path, initialize=False)
    with app.app_context():
        with pytest.raises(
            RuntimeError,
            match=(
                rf"{id_conflicts} ID conflicts, {email_conflicts} "
                r"normalized-email conflicts"
            ),
        ):
            initialize_database()

    with sqlite3.connect(database_path) as connection:
        assert connection.execute(
            "SELECT type, name, tbl_name, sql FROM sqlite_master "
            "ORDER BY type, name"
        ).fetchall() == before_schema
        assert connection.execute(
            "SELECT id, name, email, password_hash FROM users"
        ).fetchall() == before_active
        assert connection.execute(
            'SELECT id, name, email, password_hash FROM "user"'
        ).fetchall() == before_legacy


def test_operator_mapping_preparation_allows_explicit_reconciliation(tmp_path):
    database_path = tmp_path / "manual-legacy-reconciliation.sqlite"
    app = _app_for_database(database_path)
    with app.app_context():
        company = Company(name="Active account workspace", slug="manual-active")
        db.session.add(company)
        db.session.flush()
        target = User(
            name="Active account",
            email="active-account@example.test",
            password_hash="active-hash",
            company_id=company.id,
        )
        db.session.add(target)
        db.session.commit()
        target_id = target.id
        target_before = (
            target.id,
            target.name,
            target.email,
            target.password_hash,
            target.company_id,
        )
        db.session.remove()
        with sqlite3.connect(database_path) as connection:
            connection.execute(
                'CREATE TABLE "user" '
                "(id INTEGER PRIMARY KEY, name TEXT, email TEXT, password_hash TEXT)"
            )
            connection.execute(
                'INSERT INTO "user" VALUES '
                "(901, 'Legacy account', 'legacy-account@example.test', 'legacy-hash')"
            )

        with pytest.raises(RuntimeError, match="Legacy user reconciliation required"):
            initialize_database()

        prepare_legacy_user_reconciliation(db.engine)
        with sqlite3.connect(database_path) as connection:
            connection.execute(
                "INSERT INTO legacy_user_reconciliation "
                "(source_table, source_user_id, target_user_id, resolution_state, "
                "migration_revision) "
                "VALUES ('user', 901, ?, 'manually_reconciled', 'operator-approved')",
                (target_id,),
            )

        initialize_database()

        target_after = tuple(
            db.session.execute(
                text(
                    "SELECT id, name, email, password_hash, company_id "
                    "FROM users WHERE id=:id"
                ),
                {"id": target_id},
            ).one()
        )
        assert target_after == target_before
        assert db.session.execute(
            text('SELECT COUNT(*) FROM "user" WHERE id=901')
        ).scalar_one() == 1
        assert db.session.execute(
            text(
                "SELECT resolution_state FROM legacy_user_reconciliation "
                "WHERE source_user_id=901"
            )
        ).scalar_one() == "manually_reconciled"


@pytest.mark.parametrize(
    ("target_exists", "resolution_state", "ignore_checks", "error_match"),
    [
        (False, "manually_reconciled", False, "Legacy user reconciliation required"),
        (True, "invalid-state", True, "Legacy user reconciliation required"),
    ],
)
def test_invalid_legacy_mappings_fail_before_initialization_changes_data(
    tmp_path, target_exists, resolution_state, ignore_checks, error_match
):
    database_path = tmp_path / "invalid-legacy-mapping.sqlite"
    app = _app_for_database(database_path)
    with app.app_context():
        company = Company(name="Mapping target workspace", slug="mapping-target")
        db.session.add(company)
        db.session.flush()
        target = User(
            name="Mapping target",
            email="mapping-target@example.test",
            password_hash="target-hash",
            company_id=company.id,
        )
        db.session.add(target)
        db.session.commit()
        target_id = target.id
        db.session.remove()
        with sqlite3.connect(database_path) as connection:
            connection.execute(
                'CREATE TABLE "user" '
                "(id INTEGER PRIMARY KEY, name TEXT, email TEXT, password_hash TEXT)"
            )
            connection.execute(
                'INSERT INTO "user" VALUES '
                "(902, 'Legacy account', 'legacy-902@example.test', 'legacy-hash')"
            )
            if ignore_checks:
                connection.execute("PRAGMA ignore_check_constraints=ON")
            connection.execute(
                "INSERT INTO legacy_user_reconciliation "
                "(source_table, source_user_id, target_user_id, resolution_state, "
                "migration_revision) VALUES ('user', 902, ?, ?, 'test')",
                (target_id if target_exists else 999999, resolution_state),
            )
            connection.commit()
            source_before = connection.execute(
                'SELECT id, name, email, password_hash FROM "user"'
            ).fetchall()
            mapping_before = connection.execute(
                "SELECT source_user_id, target_user_id, resolution_state "
                "FROM legacy_user_reconciliation"
            ).fetchall()

        with pytest.raises(RuntimeError, match=error_match):
            initialize_database()

        with sqlite3.connect(database_path) as connection:
            assert connection.execute(
                'SELECT id, name, email, password_hash FROM "user"'
            ).fetchall() == source_before
            assert connection.execute(
                "SELECT source_user_id, target_user_id, resolution_state "
                "FROM legacy_user_reconciliation"
            ).fetchall() == mapping_before
            assert connection.execute(
                "SELECT id, name, email, password_hash FROM users WHERE id=?",
                (target_id,),
            ).fetchone() == (
                target_id,
                "Mapping target",
                "mapping-target@example.test",
                "target-hash",
            )


@pytest.mark.parametrize(
    "invalid_schema",
    [
        "cascade_fk",
        "wrong_id_type",
        "nullable_revision",
        "broadened_state_check",
        "broadened_source_check",
        "wrong_source_length",
    ],
)
def test_initialize_rejects_malformed_legacy_mapping_schema(
    tmp_path, invalid_schema
):
    database_path = tmp_path / f"malformed-map-{invalid_schema}.sqlite"
    app = _app_for_database(database_path)
    with app.app_context():
        company = Company(name="Schema validation workspace", slug="schema-validation")
        db.session.add(company)
        db.session.flush()
        target = User(
            name="Schema validation target",
            email="schema-target@example.test",
            password_hash="target-hash",
            company_id=company.id,
        )
        db.session.add(target)
        db.session.commit()
        target_id = target.id
        db.session.remove()

        with sqlite3.connect(database_path) as connection:
            connection.execute(
                'CREATE TABLE "user" '
                "(id INTEGER PRIMARY KEY, name TEXT, email TEXT, password_hash TEXT)"
            )
            connection.execute(
                'INSERT INTO "user" VALUES '
                "(903, 'Legacy account', 'legacy-903@example.test', 'legacy-hash')"
            )
            connection.execute("DROP TABLE legacy_user_reconciliation")

            source_id_type = (
                "BIGINT" if invalid_schema == "wrong_id_type" else "INTEGER"
            )
            source_table_type = (
                "VARCHAR(128)"
                if invalid_schema == "wrong_source_length"
                else "VARCHAR(64)"
            )
            source_check = (
                "source_table IN ('user', 'legacy_user')"
                if invalid_schema == "broadened_source_check"
                else "source_table = 'user'"
            )
            migration_revision_column = (
                "VARCHAR(80) NULL"
                if invalid_schema == "nullable_revision"
                else "VARCHAR(80) NOT NULL"
            )
            state_check = (
                "resolution_state IN "
                "('copied', 'manually_reconciled', 'rogue')"
                if invalid_schema == "broadened_state_check"
                else "resolution_state IN ('copied', 'manually_reconciled')"
            )
            delete_action = (
                "CASCADE" if invalid_schema == "cascade_fk" else "RESTRICT"
            )
            connection.execute(
                f"""
                CREATE TABLE legacy_user_reconciliation (
                    source_table {source_table_type} NOT NULL
                        CONSTRAINT ck_legacy_user_reconciliation_source_table
                        CHECK ({source_check}),
                    source_user_id {source_id_type} NOT NULL,
                    target_user_id INTEGER NOT NULL,
                    resolution_state VARCHAR(32) NOT NULL
                        CONSTRAINT ck_legacy_user_reconciliation_resolution_state
                        CHECK ({state_check}),
                    migration_revision {migration_revision_column},
                    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    CONSTRAINT pk_legacy_user_reconciliation
                        PRIMARY KEY (source_table, source_user_id),
                    CONSTRAINT uq_legacy_user_reconciliation_target_user_id
                        UNIQUE (target_user_id),
                    CONSTRAINT fk_legacy_user_reconciliation_target_user
                        FOREIGN KEY (target_user_id) REFERENCES users(id)
                        ON DELETE {delete_action}
                )
                """
            )
            before_schema = connection.execute(
                "SELECT type, name, tbl_name, sql FROM sqlite_master "
                "ORDER BY type, name"
            ).fetchall()
            before_active = connection.execute(
                "SELECT id, name, email, password_hash FROM users WHERE id=?",
                (target_id,),
            ).fetchone()
            before_legacy = connection.execute(
                'SELECT id, name, email, password_hash FROM "user"'
            ).fetchall()

        with pytest.raises(
            RuntimeError, match="Legacy user reconciliation metadata is invalid"
        ):
            initialize_database()

        with sqlite3.connect(database_path) as connection:
            assert connection.execute(
                "SELECT type, name, tbl_name, sql FROM sqlite_master "
                "ORDER BY type, name"
            ).fetchall() == before_schema
            assert connection.execute(
                "SELECT id, name, email, password_hash FROM users WHERE id=?",
                (target_id,),
            ).fetchone() == before_active
            assert connection.execute(
                'SELECT id, name, email, password_hash FROM "user"'
            ).fetchall() == before_legacy


def test_legacy_user_mapping_insert_failure_rolls_back_account_copy(
    tmp_path, monkeypatch
):
    database_path = tmp_path / "legacy-copy-rollback.sqlite"
    with sqlite3.connect(database_path) as connection:
        connection.executescript(
            """
            CREATE TABLE user (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                email TEXT NOT NULL,
                password_hash TEXT NOT NULL
            );
            INSERT INTO user VALUES
                (17, 'Legacy account', 'rollback@example.test', 'legacy-hash');
            """
        )

    def fail_mapping_insert(connection):
        raise RuntimeError("injected mapping insert failure")

    monkeypatch.setattr(
        schema_migrations, "_insert_legacy_user_reconciliation", fail_mapping_insert
    )
    app = _app_for_database(database_path, initialize=False)
    with app.app_context():
        with pytest.raises(RuntimeError, match="injected mapping insert failure"):
            initialize_database()

    with sqlite3.connect(database_path) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM sqlite_master "
            "WHERE type='table' AND name='users'"
        ).fetchone()[0] == 1
        assert connection.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0
        assert connection.execute(
            'SELECT id, name, email, password_hash FROM "user"'
        ).fetchall() == [
            (17, "Legacy account", "rollback@example.test", "legacy-hash")
        ]
        assert connection.execute(
            "SELECT COUNT(*) FROM sqlite_master "
            "WHERE type='table' AND name='legacy_user_reconciliation'"
        ).fetchone()[0] == 0


def test_sqlite_tenant_migration_creates_unique_named_email_index(tmp_path):
    database_path = tmp_path / "unique-user-email.sqlite"
    app = _app_for_database(database_path)
    with app.app_context():
        company = Company(name="Modern Tenant", slug="modern-tenant")
        db.session.add(company)
        db.session.flush()
        db.session.add(
            User(
                name="Existing User",
                email="existing@example.test",
                password_hash="hash",
                role="business_owner",
                company_id=company.id,
            )
        )
        db.session.commit()
        db.session.remove()
        with db.engine.begin() as connection:
            connection.exec_driver_sql("DROP INDEX ix_users_email")
            connection.exec_driver_sql(
                "CREATE INDEX ix_users_email ON users (email)"
            )
        before_user = (
            db.session.execute(
                text(
                    "SELECT id, name, email, password_hash, company_id "
                    "FROM users"
                )
            ).fetchone()
        )
        before_id = before_user.id
        upgrade_tenant_schema(db.engine)
        upgrade_tenant_schema(db.engine)
        with db.engine.begin() as connection:
            email_index_sql = connection.execute(
                text(
                    "SELECT sql FROM sqlite_master "
                    "WHERE type='index' AND name='ix_users_email'"
                )
            ).scalar_one_or_none()
            assert email_index_sql is not None
            assert "UNIQUE" in email_index_sql.upper()
            assert "lower(trim(email))" in email_index_sql.lower()
            assert inspect(connection).get_foreign_keys("users")[0]["referred_table"] == "companies"
            preserved = connection.execute(
                text(
                    "SELECT id, name, email, password_hash, company_id "
                    "FROM users"
                )
            ).fetchone()
            assert preserved.id == before_id
            assert preserved.name == before_user.name
            assert preserved.email == before_user.email
            assert preserved.password_hash == before_user.password_hash
            assert preserved.company_id == before_user.company_id

            with pytest.raises(IntegrityError):
                connection.exec_driver_sql(
                    "INSERT INTO users "
                    "(name, email, password_hash, role, company_id) "
                    "VALUES ('Duplicate', 'existing@example.test', 'hash', "
                    "'business_owner', 1)"
                )
            with pytest.raises(IntegrityError):
                connection.exec_driver_sql(
                    "INSERT INTO users "
                    "(name, email, password_hash, role, company_id) "
                    "VALUES ('Case Duplicate', 'EXISTING@EXAMPLE.TEST', 'hash', "
                    "'business_owner', 1)"
                )


def test_sqlite_tenant_migration_stops_for_duplicate_normalized_emails(tmp_path):
    database_path = tmp_path / "duplicate-user-email.sqlite"
    app = _app_for_database(database_path)
    with app.app_context():
        company = Company(name="Duplicate Tenant", slug="duplicate-tenant")
        db.session.add(company)
        db.session.flush()
        db.session.commit()
        company_id = company.id
        db.session.remove()
        with sqlite3.connect(database_path) as connection:
            connection.execute("DROP INDEX ix_users_email")
            connection.execute(
                "INSERT INTO users "
                "(name, email, password_hash, role, company_id, created_at) "
                "VALUES ('First', 'Duplicate@Example.test', 'hash', "
                "'business_owner', ?, CURRENT_TIMESTAMP)",
                (company_id,),
            )
            connection.execute(
                "INSERT INTO users "
                "(name, email, password_hash, role, company_id, created_at) "
                "VALUES ('Second', 'duplicate@example.test', 'hash', "
                "'business_owner', ?, CURRENT_TIMESTAMP)",
                (company_id,),
            )
        before_schema = db.session.execute(
            text(
                "SELECT type, name, tbl_name, sql FROM sqlite_master "
                "ORDER BY type, name"
            )
        ).fetchall()
        before_rows = db.session.execute(
            text("SELECT id, name, email, password_hash FROM users ORDER BY id")
        ).fetchall()
        with pytest.raises(RuntimeError, match="duplicate normalized email"):
            upgrade_tenant_schema(db.engine)

        after_schema = db.session.execute(
            text(
                "SELECT type, name, tbl_name, sql FROM sqlite_master "
                "ORDER BY type, name"
            )
        ).fetchall()
        rows = db.session.execute(
            text("SELECT email FROM users ORDER BY id")
        ).scalars().all()
        assert rows == ["Duplicate@Example.test", "duplicate@example.test"]
        assert after_schema == before_schema
        assert db.session.execute(
            text("SELECT id, name, email, password_hash FROM users ORDER BY id")
        ).fetchall() == before_rows


def test_legacy_user_duplicates_stop_before_destructive_schema_changes(tmp_path):
    database_path = tmp_path / "legacy-duplicates.sqlite"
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
            VALUES (17, 'First', 'Legacy@Example.test', 'hash');
            INSERT INTO user (id, name, email, password_hash)
            VALUES (18, 'Second', 'legacy@example.test', 'hash');
            """
        )

    before_schema = sqlite3.connect(database_path).execute(
        "SELECT type, name, tbl_name, sql FROM sqlite_master "
        "ORDER BY type, name"
    ).fetchall()
    before_connection = sqlite3.connect(database_path)
    before_rows = before_connection.execute(
        'SELECT id, name, email, password_hash FROM "user" ORDER BY id'
    ).fetchall()
    before_connection.close()

    engine = create_engine(f"sqlite:///{database_path}")
    try:
        with pytest.raises(RuntimeError, match="duplicate normalized email"):
            upgrade_tenant_schema(engine)
    finally:
        engine.dispose()

    connection = sqlite3.connect(database_path)
    try:
        after_schema = connection.execute(
            "SELECT type, name, tbl_name, sql FROM sqlite_master "
            "ORDER BY type, name"
        ).fetchall()
        after_rows = connection.execute(
            'SELECT id, name, email, password_hash FROM "user" ORDER BY id'
        ).fetchall()
    finally:
        connection.close()

    assert after_schema == before_schema
    assert after_rows == before_rows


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
