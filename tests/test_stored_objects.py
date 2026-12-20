from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import MetaData, inspect, text
from sqlalchemy.schema import CreateTable
from sqlalchemy.exc import IntegrityError

from datavista import create_app
from datavista.database import initialize_database
from datavista.extensions import db
from datavista.models import Company, DatasetImport, StoredObject, User
from datavista.schema_migrations import _upgrade_stored_object_metadata_schema
from datavista.tenancy import TenantIsolationError
from scripts.tenant_integrity import audit_sqlite_database


@pytest.fixture
def app(tmp_path):
    return create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "stored-object-test-secret",
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 'stored-objects.sqlite'}",
            "AUTO_INIT_DB": True,
            "SEED_DEMO_DATA": False,
        }
    )


def _company(name, slug):
    company = Company(name=name, slug=slug)
    db.session.add(company)
    db.session.flush()
    return company


def _stored_object(company_id, **kwargs):
    return StoredObject(
        company_id=company_id,
        expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
        **kwargs,
    )


def test_new_sqlite_schema_creates_tenant_scoped_object_metadata(app):
    with app.app_context():
        inspector = inspect(db.engine)
        assert "stored_objects" in inspector.get_table_names()

        columns = {
            column["name"]: column
            for column in inspector.get_columns("stored_objects")
        }
        assert columns["company_id"]["nullable"] is False
        assert columns["object_key"]["nullable"] is False
        assert columns["expires_at"]["nullable"] is False

        foreign_keys = inspector.get_foreign_keys("stored_objects")
        foreign_key_pairs = {
            (
                foreign_key["referred_table"],
                frozenset(
                    zip(
                        foreign_key["constrained_columns"],
                        foreign_key["referred_columns"],
                    )
                ),
            )
            for foreign_key in foreign_keys
        }
        assert ("companies", frozenset({("company_id", "id")})) in foreign_key_pairs
        assert (
            "dataset_imports",
            frozenset(
                {
                    ("company_id", "company_id"),
                    ("dataset_import_id", "id"),
                }
            ),
        ) in foreign_key_pairs
        assert (
            "users",
            frozenset(
                {
                    ("company_id", "company_id"),
                    ("created_by_user_id", "id"),
                }
            ),
        ) in foreign_key_pairs
        assert any(
            constraint["column_names"] == ["object_key"]
            for constraint in inspector.get_unique_constraints("stored_objects")
        )


def test_existing_sqlite_database_gets_additive_object_table_upgrade(tmp_path):
    database_path = tmp_path / "existing.sqlite"
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "existing-database-test-secret",
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{database_path}",
            "AUTO_INIT_DB": False,
            "SEED_DEMO_DATA": False,
        }
    )

    with app.app_context():
        old_tables = [
            table
            for table in db.Model.metadata.sorted_tables
            if table.name != "stored_objects"
        ]
        db.Model.metadata.create_all(db.engine, tables=old_tables)
        with db.engine.begin() as connection:
            connection.exec_driver_sql(
                "CREATE TABLE schema_migrations "
                "(revision VARCHAR(80) PRIMARY KEY, applied_at DATETIME NOT NULL)"
            )
            connection.execute(
                text(
                    "INSERT INTO schema_migrations (revision, applied_at) "
                    "VALUES (:revision, CURRENT_TIMESTAMP)"
                ),
                [
                    {"revision": "20261214_saas_tenant_foundation"},
                    {"revision": "20261215_tenant_integrity_constraints"},
                ],
            )
            connection.exec_driver_sql(
                "CREATE INDEX ix_existing_dataset_preserved "
                "ON dataset_imports (dataset_name)"
            )
            connection.exec_driver_sql(
                """
                CREATE TRIGGER trg_existing_dataset_preserved
                AFTER UPDATE ON dataset_imports
                BEGIN
                    SELECT 1;
                END
                """
            )

        company = _company("Existing workspace", "existing-workspace")
        dataset = DatasetImport(
            company_id=company.id,
            dataset_name="Existing dataset",
            is_synthetic=False,
            records_imported=3,
        )
        db.session.add(dataset)
        db.session.commit()
        dataset_id = dataset.id

        initialize_database()

        assert "stored_objects" in inspect(db.engine).get_table_names()
        assert db.session.get(DatasetImport, dataset_id).dataset_name == "Existing dataset"
        assert db.session.execute(
            text(
                "SELECT COUNT(*) FROM schema_migrations "
                "WHERE revision='20261218_temporary_object_metadata'"
            )
        ).scalar_one() == 1
        assert db.session.execute(
            text(
                "SELECT COUNT(*) FROM sqlite_master "
                "WHERE type='table' AND name='dataset_imports'"
            )
        ).scalar_one() == 1
        assert any(
            index["name"] == "ix_existing_dataset_preserved"
            for index in inspect(db.engine).get_indexes("dataset_imports")
        )
        assert db.session.execute(
            text(
                "SELECT COUNT(*) FROM sqlite_master "
                "WHERE type='trigger' AND name='trg_existing_dataset_preserved'"
            )
        ).scalar_one() == 1


def test_object_metadata_defaults_and_safe_filename(app):
    with app.app_context():
        company = _company("Metadata workspace", "metadata-workspace")
        stored_object = _stored_object(
            company.id,
            original_filename="../../sales report.csv",
            checksum_sha256="A" * 64,
        )
        db.session.add(stored_object)
        db.session.commit()

        assert stored_object.id
        assert stored_object.lifecycle_status == "pending"
        assert stored_object.storage_provider == "cloudflare_r2"
        assert stored_object.purpose == "temporary_upload"
        assert stored_object.original_filename == "sales_report.csv"
        assert stored_object.checksum_sha256 == "a" * 64
        assert stored_object.object_key.startswith(
            f"tenants/{company.id}/temporary-uploads/"
        )
        assert len(stored_object.object_key.rsplit("/", 1)[-1]) == 32
        assert stored_object.created_at is not None
        assert stored_object.expires_at > stored_object.created_at
        assert stored_object.upload_completed_at is None
        assert stored_object.import_completed_at is None
        assert stored_object.deleted_at is None


def test_object_metadata_requires_tenant_and_rejects_cross_tenant_links(app):
    with app.app_context():
        company_a = _company("Tenant A", "object-tenant-a")
        company_b = _company("Tenant B", "object-tenant-b")
        dataset_b = DatasetImport(
            company_id=company_b.id,
            dataset_name="Tenant B dataset",
            is_synthetic=False,
            records_imported=0,
        )
        db.session.add(dataset_b)
        dataset_a = DatasetImport(
            company_id=company_a.id,
            dataset_name="Tenant A dataset",
            is_synthetic=False,
            records_imported=0,
        )
        user_a = User(
            company_id=company_a.id,
            name="Tenant A user",
            email="object-tenant-a@example.test",
            password_hash="test-hash",
        )
        user_b = User(
            company_id=company_b.id,
            name="Tenant B user",
            email="object-tenant-b@example.test",
            password_hash="test-hash",
        )
        db.session.add_all([dataset_a, user_a, user_b])
        db.session.commit()

        valid_object = _stored_object(
            company_a.id,
            dataset_import_id=dataset_a.id,
            created_by_user_id=user_a.id,
        )
        db.session.add(valid_object)
        db.session.commit()
        assert valid_object.dataset_import_id == dataset_a.id
        assert valid_object.created_by_user_id == user_a.id

        with pytest.raises(TenantIsolationError):
            db.session.add(
                _stored_object(
                    company_a.id,
                    dataset_import_id=dataset_b.id,
                )
            )
            db.session.commit()
        db.session.rollback()

        with pytest.raises(TenantIsolationError):
            db.session.add(
                _stored_object(
                    company_a.id,
                    created_by_user_id=user_b.id,
                )
            )
            db.session.commit()
        db.session.rollback()

        with pytest.raises(IntegrityError):
            db.session.execute(
                StoredObject.__table__.insert().values(
                    id=str(uuid4()),
                    company_id=None,
                    object_key="tenants/none/temporary-uploads/required",
                    created_at=datetime.now(timezone.utc),
                    expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
                )
            )
            db.session.commit()
        db.session.rollback()

        with pytest.raises(IntegrityError):
            db.session.execute(
                StoredObject.__table__.insert().values(
                    id=str(uuid4()),
                    company_id=company_a.id,
                    dataset_import_id=dataset_b.id,
                    object_key="tenants/cross-tenant/temporary-uploads/invalid",
                    created_at=datetime.now(timezone.utc),
                    expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
                )
            )
            db.session.commit()
        db.session.rollback()


def test_object_key_is_unique(app):
    with app.app_context():
        company = _company("Unique key workspace", "unique-key-workspace")
        key = StoredObject.new_object_key(company.id)
        db.session.add(_stored_object(company.id, object_key=key))
        db.session.commit()

        db.session.add(_stored_object(company.id, object_key=key))
        with pytest.raises(IntegrityError):
            db.session.commit()
        db.session.rollback()


def test_object_key_must_match_tenant_and_generated_format(app):
    with app.app_context():
        company = _company("Key format workspace", "key-format-workspace")
        key = StoredObject.new_object_key(company.id)
        assert StoredObject(company_id=company.id, object_key=key).object_key == key

        invalid_keys = (
            "tenants/other/temporary-uploads/" + "a" * 32,
            f"tenants/{company.id + 1}/temporary-uploads/" + "a" * 32,
            f"tenants/{company.id}/temporary-uploads/not-a-uuid",
            f"tenants/{company.id}/temporary-uploads/" + "g" * 32,
        )
        for key in invalid_keys:
            with pytest.raises(ValueError, match="tenant and generated-key format"):
                StoredObject(company_id=company.id, object_key=key)


def test_lifecycle_transitions_and_timestamp_requirements(app):
    with app.app_context():
        company = _company("Lifecycle workspace", "lifecycle-workspace")
        stored_object = _stored_object(company.id)
        db.session.add(stored_object)
        db.session.flush()

        uploaded_at = datetime.now(timezone.utc) + timedelta(seconds=1)
        imported_at = uploaded_at + timedelta(seconds=1)
        deleted_at = imported_at + timedelta(seconds=1)
        stored_object.verified_content_type = "text/csv"
        stored_object.verified_size_bytes = 128
        stored_object.transition_to("uploaded", at=uploaded_at)
        stored_object.transition_to("processing")
        stored_object.transition_to("consumed", at=imported_at)
        stored_object.transition_to("delete_pending")
        stored_object.transition_to("deleted", at=deleted_at)
        db.session.commit()

        assert stored_object.lifecycle_status == "deleted"
        assert stored_object.upload_completed_at is not None
        assert stored_object.import_completed_at is not None
        assert stored_object.deleted_at is not None

        with pytest.raises(ValueError, match="cannot transition"):
            stored_object.transition_to("uploaded")
        with pytest.raises(ValueError, match="lifecycle status is invalid"):
            stored_object.lifecycle_status = "unknown"
        with pytest.raises(ValueError, match="cannot transition from deleted to pending"):
            stored_object.lifecycle_status = "pending"


def test_direct_lifecycle_assignment_cannot_bypass_transition_api(app):
    with app.app_context():
        company = _company("Transition workspace", "transition-workspace")
        stored_object = _stored_object(company.id)
        with pytest.raises(ValueError, match="cannot transition from pending to uploaded"):
            stored_object.lifecycle_status = "uploaded"

        stored_object.verified_content_type = "text/csv"
        stored_object.verified_size_bytes = 12
        stored_object.transition_to("uploaded")
        stored_object.transition_to("processing")
        assert stored_object.lifecycle_status == "processing"


def test_lifecycle_and_verified_metadata_constraints_reject_invalid_values(app):
    with app.app_context():
        company = _company("Invalid metadata workspace", "invalid-metadata-workspace")
        now = datetime.now(timezone.utc)
        invalid_rows = [
            {
                "id": str(uuid4()),
                "company_id": company.id,
                "object_key": "tenants/other/temporary-uploads/" + "a" * 32,
                "created_at": now,
                "expires_at": now + timedelta(hours=1),
            },
            {
                "id": str(uuid4()),
                "company_id": company.id,
                "object_key": (
                    f"tenants/{company.id}/temporary-uploads/" + "g" * 32
                ),
                "created_at": now,
                "expires_at": now + timedelta(hours=1),
            },
            {
                "id": str(uuid4()),
                "company_id": company.id,
                "object_key": "tenants/invalid/temporary-uploads/status",
                "lifecycle_status": "unknown",
                "created_at": now,
                "expires_at": now + timedelta(hours=1),
            },
            {
                "id": str(uuid4()),
                "company_id": company.id,
                "object_key": "tenants/invalid/temporary-uploads/uploaded",
                "lifecycle_status": "uploaded",
                "created_at": now,
                "expires_at": now + timedelta(hours=1),
            },
        ]

        for values in invalid_rows:
            with pytest.raises(IntegrityError):
                db.session.execute(StoredObject.__table__.insert().values(**values))
                db.session.commit()
            db.session.rollback()

        with pytest.raises(ValueError, match="SHA-256 checksum"):
            _stored_object(
                company.id,
                checksum_sha256="not-a-checksum",
            )
        for invalid_checksum in ("g" * 64, "a" * 63, "a" * 65):
            with pytest.raises(IntegrityError):
                db.session.execute(
                    StoredObject.__table__.insert().values(
                        id=str(uuid4()),
                        company_id=company.id,
                        object_key=StoredObject.new_object_key(company.id),
                        checksum_sha256=invalid_checksum,
                        created_at=now,
                        expires_at=now + timedelta(hours=1),
                    )
                )
                db.session.commit()
            db.session.rollback()
        with pytest.raises(ValueError, match="content type"):
            _stored_object(
                company.id,
                verified_content_type="text/csv\r\nX-Injected: yes",
            )


@pytest.mark.parametrize(
    "mismatch",
    ["lifecycle_check", "checksum_check", "object_key_check", "expiry_index"],
)
def test_existing_partial_object_table_is_rejected_without_recording_revision(
    tmp_path, mismatch
):
    database_path = tmp_path / f"mismatched-{mismatch}.sqlite"
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "mismatch-test-secret",
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{database_path}",
            "AUTO_INIT_DB": False,
            "SEED_DEMO_DATA": False,
        }
    )

    with app.app_context():
        with db.engine.begin() as connection:
            existing_tables = [
                table
                for table in db.Model.metadata.sorted_tables
                if table.name != "stored_objects"
            ]
            db.Model.metadata.create_all(connection, tables=existing_tables)
            connection.exec_driver_sql(
                "CREATE TABLE schema_migrations "
                "(revision VARCHAR(80) PRIMARY KEY, applied_at DATETIME NOT NULL)"
            )
            connection.execute(
                text(
                    "INSERT INTO schema_migrations (revision, applied_at) "
                    "VALUES (:revision, CURRENT_TIMESTAMP)"
                ),
                [
                    {"revision": "20261214_saas_tenant_foundation"},
                    {"revision": "20261215_tenant_integrity_constraints"},
                ],
            )

            existing_metadata = MetaData()
            existing_metadata.reflect(bind=connection)
            stored_table = StoredObject.__table__.to_metadata(existing_metadata)
            missing_check = {
                "lifecycle_check": "ck_stored_objects_lifecycle_status",
                "checksum_check": "ck_stored_objects_checksum_sha256_hex",
                "object_key_check": "ck_stored_objects_object_key_format",
            }.get(mismatch)
            if missing_check:
                constraint = next(
                    check
                    for check in stored_table.constraints
                    if getattr(check, "name", None) == missing_check
                )
                stored_table.constraints.remove(constraint)
            connection.execute(CreateTable(stored_table))
            for index in stored_table.indexes:
                index.create(bind=connection)
            if mismatch == "expiry_index":
                connection.exec_driver_sql(
                    "DROP INDEX ix_stored_objects_lifecycle_expires_at"
                )

        with pytest.raises(RuntimeError, match="migration failed"):
            _upgrade_stored_object_metadata_schema(db.engine)

        assert db.session.execute(
            text(
                "SELECT COUNT(*) FROM schema_migrations "
                "WHERE revision='20261218_temporary_object_metadata'"
            )
        ).scalar_one() == 0


def test_object_metadata_revision_is_recorded_without_rebuilding_tables(app):
    with app.app_context():
        before_tables = set(inspect(db.engine).get_table_names())
        before_company_count = Company.query.count()
        initialize_database()
        after_tables = set(inspect(db.engine).get_table_names())

        assert "stored_objects" in after_tables
        assert before_tables.issubset(after_tables)
        assert Company.query.count() == before_company_count
        assert db.session.execute(
            text(
                "SELECT COUNT(*) FROM schema_migrations "
                "WHERE revision='20261218_temporary_object_metadata'"
            )
        ).scalar_one() == 1


def test_read_only_tenant_diagnostics_include_stored_objects(app):
    with app.app_context():
        database_path = db.engine.url.database

    report = audit_sqlite_database(database_path)

    assert "stored_objects" in report["tenant_row_counts"]
    assert "stored_objects" not in report["missing_tenant_tables"]
    assert (
        "stored_objects.dataset_import_id->dataset_imports.id"
        not in report["missing_composite_tenant_foreign_keys"]
    )
    assert (
        "stored_objects.created_by_user_id->users.id"
        not in report["missing_composite_tenant_foreign_keys"]
    )
