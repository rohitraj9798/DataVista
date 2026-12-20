import hashlib
import io
import re
from datetime import timedelta
from uuid import uuid4

import pytest
from werkzeug.security import generate_password_hash

from datavista import create_app
from datavista.extensions import db
from datavista.models import Company, DatasetImport, ImportedSale, StoredObject, User
from datavista.object_storage import (
    ObjectMetadata,
    ObjectStorageError,
    ObjectTooLarge,
    PresignedUpload,
)
from datavista.temporary_uploads import claim_upload, cleanup_temporary_uploads, utcnow


_CSV = (
    b"order_id,order_date,product_name,quantity,unit_price\n"
    b"order-1,2024-01-01,Product,1,10\n"
)


class FakeStorage:
    def __init__(self):
        self.objects = {}
        self.issued = []
        self.download_limits = []
        self.head_size_overrides = {}
        self.delete_fail = False

    def presign_put_bounded(self, object_key, content_type, content_length):
        upload = PresignedUpload(
            url="https://r2.example.test/signed-upload",
            headers={"Content-Type": content_type},
            expires_at=utcnow() + timedelta(minutes=5),
        )
        self.issued.append((object_key, upload, content_length))
        return upload

    def put_latest(self, content, head_size=None):
        object_key = self.issued[-1][0]
        self.objects[object_key] = content
        if head_size is not None:
            self.head_size_overrides[object_key] = head_size
        return object_key

    def head_object(self, object_key):
        content = self.objects.get(object_key)
        if content is None:
            return None
        size = self.head_size_overrides.get(object_key, len(content))
        return ObjectMetadata(size_bytes=size, content_type="application/x-untrusted")

    def download_bounded(self, object_key, max_bytes):
        self.download_limits.append((object_key, max_bytes))
        content = self.objects[object_key]
        if len(content) > max_bytes:
            raise ObjectTooLarge()
        return content

    def delete_object(self, object_key):
        if self.delete_fail:
            raise ObjectStorageError("delete_failed")
        self.objects.pop(object_key, None)


@pytest.fixture
def app(tmp_path):
    application = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "temporary-upload-test-secret",
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 'uploads.sqlite'}",
            "AUTO_INIT_DB": True,
            "SEED_DEMO_DATA": False,
            "UPLOAD_MAX_FILE_BYTES": 200,
            "TEMP_UPLOAD_INITIATE_LIMIT": 20,
            "WTF_CSRF_ENABLED": True,
        }
    )
    application.extensions["datavista_object_storage"] = FakeStorage()
    return application


def _new_user(app, role="business_owner", company_name=None):
    with app.app_context():
        if company_name is None:
            company = Company.query.filter_by(slug="test-workspace").one()
        else:
            company = Company(name=company_name, slug=f"{company_name}-{uuid4().hex[:8]}")
            db.session.add(company)
            db.session.flush()
        user = User(
            name="Upload tester",
            email=f"{uuid4().hex}@example.test",
            password_hash=generate_password_hash("SecurePass123!"),
            role=role,
            company_id=company.id,
        )
        db.session.add(user)
        db.session.commit()
        return user.id, company.id


def _client(app, user_id, company_id):
    client = app.test_client()
    with client.session_transaction() as browser_session:
        browser_session["uid"] = user_id
        browser_session["company_id"] = company_id
    response = client.get("/data-import")
    assert response.status_code == 200
    csrf = re.search(rb'<meta name="csrf-token" content="([^"]+)"', response.data)
    assert csrf is not None
    return client, {"X-CSRFToken": csrf.group(1).decode()}


def _initiate(client, headers, filename="sales.csv", content=_CSV, **overrides):
    payload = {
        "filename": filename,
        "content_type": (
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            if filename.endswith(".xlsx")
            else "text/csv"
        ),
        "size_bytes": len(content),
        **overrides,
    }
    return client.post("/api/uploads/initiate", json=payload, headers=headers)


def _upload_and_validate(app, client, headers, content=_CSV, head_size=None):
    initiated = _initiate(client, headers, content=content)
    assert initiated.status_code == 201
    upload_id = initiated.get_json()["upload_id"]
    storage = app.extensions["datavista_object_storage"]
    assert storage.issued[-1][2] == len(content)
    object_key = storage.put_latest(content, head_size=head_size)
    validated = client.post(
        "/api/uploads/validate",
        json={"upload_id": upload_id},
        headers=headers,
    )
    return upload_id, object_key, validated


def test_upload_requires_auth_role_and_csrf(app):
    anonymous = app.test_client()
    login_page = anonymous.get("/login")
    anonymous_csrf = re.search(
        rb'<meta name="csrf-token" content="([^"]+)"', login_page.data
    )
    assert anonymous_csrf is not None
    assert anonymous.post(
        "/api/uploads/initiate",
        json={"filename": "sales.csv", "content_type": "text/csv", "size_bytes": 1},
        headers={"X-CSRFToken": anonymous_csrf.group(1).decode()},
    ).status_code == 401
    refreshed_login_page = anonymous.get("/login")
    refreshed_csrf = re.search(
        rb'<meta name="csrf-token" content="([^"]+)"', refreshed_login_page.data
    )
    assert refreshed_csrf is not None
    assert anonymous.post(
        "/api/uploads/validate",
        json={"upload_id": str(uuid4())},
        headers={"X-CSRFToken": refreshed_csrf.group(1).decode()},
    ).status_code == 401

    viewer_id, viewer_company = _new_user(app, role="viewer")
    viewer, viewer_headers = _client(app, viewer_id, viewer_company)
    assert _initiate(viewer, viewer_headers).status_code == 403
    assert viewer.post(
        "/api/uploads/validate",
        json={"upload_id": str(uuid4())},
        headers=viewer_headers,
    ).status_code == 403

    owner_id, owner_company = _new_user(app)
    owner, owner_headers = _client(app, owner_id, owner_company)
    assert _initiate(owner, {}).status_code == 400
    assert owner.post(
        "/api/uploads/validate", json={"upload_id": str(uuid4())}
    ).status_code == 400
    assert _initiate(owner, owner_headers).status_code == 201


def test_initiation_rejects_bad_metadata_and_early_oversize(app):
    user_id, company_id = _new_user(app)
    client, headers = _client(app, user_id, company_id)

    assert _initiate(
        client, headers, filename="report.pdf", content_type="text/csv"
    ).status_code == 400
    assert _initiate(
        client, headers, content_type="text/html"
    ).status_code == 400
    assert _initiate(client, headers, size_bytes=True).status_code == 400
    assert _initiate(client, headers, size_bytes=201).status_code == 413
    with app.app_context():
        assert StoredObject.query.count() == 0


def test_upload_validation_hashes_content_ignores_r2_content_type_and_completion_is_idempotent(app):
    user_id, company_id = _new_user(app)
    client, headers = _client(app, user_id, company_id)
    upload_id, object_key, validated = _upload_and_validate(app, client, headers)

    assert validated.status_code == 200
    assert validated.get_json()["upload_id"] == upload_id
    with app.app_context():
        stored = db.session.get(StoredObject, upload_id)
        assert stored.company_id == company_id
        assert stored.original_filename == "sales.csv"
        assert stored.verified_size_bytes == len(_CSV)
        assert stored.checksum_sha256 == hashlib.sha256(_CSV).hexdigest()
        assert stored.lifecycle_status == "uploaded"
        assert stored.object_key == object_key

    complete = client.post(
        "/api/uploads/complete",
        json={"upload_id": upload_id},
        headers=headers,
    )
    assert complete.status_code == 201
    import_id = complete.get_json()["import_id"]
    retry = client.post(
        "/api/uploads/complete",
        json={"upload_id": upload_id},
        headers=headers,
    )
    assert retry.status_code == 200
    assert retry.get_json()["import_id"] == import_id
    with app.app_context():
        assert DatasetImport.query.filter_by(company_id=company_id).count() == 1
        assert ImportedSale.query.filter_by(dataset_import_id=import_id).count() == 1
        stored = db.session.get(StoredObject, upload_id)
        assert stored.lifecycle_status == "deleted"
        assert stored.dataset_import_id == import_id
        assert stored.import_completed_at is not None
    storage = app.extensions["datavista_object_storage"]
    assert object_key not in storage.objects
    assert [limit for _, limit in storage.download_limits] == [200, 200]


def test_tenant_isolation_and_completion_rejects_client_object_keys(app):
    owner_id, owner_company = _new_user(app)
    owner, owner_headers = _client(app, owner_id, owner_company)
    upload_id, _, validated = _upload_and_validate(app, owner, owner_headers)
    assert validated.status_code == 200

    other_id, other_company = _new_user(app, company_name="Other Tenant")
    other, other_headers = _client(app, other_id, other_company)
    cross_tenant = other.post(
        "/api/uploads/complete",
        json={"upload_id": upload_id},
        headers=other_headers,
    )
    assert cross_tenant.status_code == 404
    storage = app.extensions["datavista_object_storage"]
    download_count = len(storage.download_limits)
    cross_tenant_validation = other.post(
        "/api/uploads/validate",
        json={"upload_id": upload_id},
        headers=other_headers,
    )
    assert cross_tenant_validation.status_code == 404
    assert len(storage.download_limits) == download_count
    rejected_key = owner.post(
        "/api/uploads/complete",
        json={"upload_id": upload_id, "object_key": "tenants/1/private"},
        headers=owner_headers,
    )
    assert rejected_key.status_code == 400


def test_oversized_actual_object_is_bounded_and_never_imported(app):
    user_id, company_id = _new_user(app)
    client, headers = _client(app, user_id, company_id)
    oversized = b"x" * 201
    initiated = _initiate(
        client, headers, content=oversized, size_bytes=10
    )
    assert initiated.status_code == 201
    upload_id = initiated.get_json()["upload_id"]
    storage = app.extensions["datavista_object_storage"]
    object_key = storage.put_latest(oversized, head_size=10)
    validated = client.post(
        "/api/uploads/validate",
        json={"upload_id": upload_id},
        headers=headers,
    )

    assert validated.status_code == 413
    storage = app.extensions["datavista_object_storage"]
    assert storage.download_limits[-1] == (object_key, 200)
    assert object_key not in storage.objects
    with app.app_context():
        assert DatasetImport.query.filter_by(company_id=company_id).count() == 0
        assert db.session.get(StoredObject, upload_id).lifecycle_status == "deleted"


def test_changed_object_checksum_is_rejected_before_import(app):
    user_id, company_id = _new_user(app)
    client, headers = _client(app, user_id, company_id)
    upload_id, object_key, validated = _upload_and_validate(app, client, headers)
    assert validated.status_code == 200
    storage = app.extensions["datavista_object_storage"]
    storage.objects[object_key] = _CSV.replace(b"Product", b"Changed")

    response = client.post(
        "/api/uploads/complete",
        json={"upload_id": upload_id},
        headers=headers,
    )
    assert response.status_code == 400
    with app.app_context():
        assert DatasetImport.query.filter_by(company_id=company_id).count() == 0


def test_concurrent_claim_and_stale_claim_recovery(app):
    user_id, company_id = _new_user(app)
    client, headers = _client(app, user_id, company_id)
    upload_id, _, validated = _upload_and_validate(app, client, headers)
    assert validated.status_code == 200

    with app.app_context():
        first, first_claim = claim_upload(upload_id, company_id)
        second, second_claim = claim_upload(upload_id, company_id)
        assert first is not None and first_claim
        assert second is None and second_claim is None
        first.processing_lease_expires_at = utcnow() - timedelta(seconds=1)
        db.session.commit()

        recovered, recovered_claim = claim_upload(upload_id, company_id)
        assert recovered is not None
        assert recovered_claim != first_claim
        assert recovered.processing_attempts == 2


def test_import_transaction_failure_releases_claim_without_dataset(app, monkeypatch):
    import docs.routes as routes
    from sqlalchemy.exc import SQLAlchemyError

    user_id, company_id = _new_user(app)
    client, headers = _client(app, user_id, company_id)
    upload_id, _, validated = _upload_and_validate(app, client, headers)
    assert validated.status_code == 200
    monkeypatch.setattr(
        routes,
        "_create_dataset_records",
        lambda *args: (_ for _ in ()).throw(SQLAlchemyError("injected failure")),
    )

    response = client.post(
        "/api/uploads/complete",
        json={"upload_id": upload_id},
        headers=headers,
    )
    assert response.status_code == 500
    with app.app_context():
        assert DatasetImport.query.filter_by(company_id=company_id).count() == 0
        stored = db.session.get(StoredObject, upload_id)
        assert stored.lifecycle_status == "uploaded"
        assert stored.dataset_import_id is None


def test_delete_failure_remains_retryable_and_cleanup_is_idempotent(app):
    user_id, company_id = _new_user(app)
    client, headers = _client(app, user_id, company_id)
    upload_id, object_key, validated = _upload_and_validate(app, client, headers)
    assert validated.status_code == 200
    storage = app.extensions["datavista_object_storage"]
    storage.delete_fail = True

    response = client.post(
        "/api/uploads/complete",
        json={"upload_id": upload_id},
        headers=headers,
    )
    assert response.status_code == 201
    assert response.get_json()["cleanup_pending"] is True
    assert object_key in storage.objects
    with app.app_context():
        assert db.session.get(StoredObject, upload_id).lifecycle_status == "delete_pending"

    storage.delete_fail = False
    with app.app_context():
        results = cleanup_temporary_uploads(storage, batch_size=10)
        again = cleanup_temporary_uploads(storage, batch_size=10)
        assert results["deleted"] == 1
        assert again["selected"] == 0
        assert db.session.get(StoredObject, upload_id).lifecycle_status == "deleted"


def test_cleanup_reconciles_replayed_put_after_url_expiry_and_retries_delete(app):
    user_id, company_id = _new_user(app)
    storage = app.extensions["datavista_object_storage"]
    now = utcnow()
    with app.app_context():
        record = StoredObject(
            company_id=company_id,
            created_at=now - timedelta(minutes=20),
            expires_at=now - timedelta(minutes=5),
            verified_content_type="text/csv",
            verified_size_bytes=1,
        )
        db.session.add(record)
        db.session.flush()
        record.transition_to("uploaded", at=now - timedelta(minutes=20))
        record.transition_to("processing", at=now - timedelta(minutes=15))
        record.transition_to("delete_pending", at=now - timedelta(minutes=10))
        record.transition_to("deleted", at=now - timedelta(minutes=7))
        db.session.commit()
        upload_id, object_key = record.id, record.object_key
        storage.objects[object_key] = b"replayed"

        dry_run = cleanup_temporary_uploads(
            storage, batch_size=10, dry_run=True, now=now
        )
        assert dry_run["selected"] == 1
        assert object_key in storage.objects
        assert db.session.get(StoredObject, upload_id).cleanup_reconciled_at is None

        storage.delete_fail = True
        failed = cleanup_temporary_uploads(storage, batch_size=10, now=now)
        assert failed["failed"] == 1
        assert db.session.get(StoredObject, upload_id).cleanup_reconciled_at is None
        assert object_key in storage.objects

        storage.delete_fail = False
        reconciled = cleanup_temporary_uploads(storage, batch_size=10, now=now)
        assert reconciled["reconciled"] == 1
        assert object_key not in storage.objects
        assert db.session.get(StoredObject, upload_id).cleanup_reconciled_at is not None
        assert cleanup_temporary_uploads(storage, batch_size=10, now=now)["selected"] == 0

        storage.objects[object_key] = b"late-in-flight-replay"
        later = cleanup_temporary_uploads(
            storage,
            batch_size=10,
            now=now + timedelta(hours=1, seconds=1),
        )
        assert later["reconciled"] == 1
        assert object_key not in storage.objects


def test_cleanup_handles_expiry_stale_claims_and_tenant_scoping(app):
    first_id, first_company = _new_user(app)
    second_id, second_company = _new_user(app, company_name="Cleanup Tenant")
    storage = app.extensions["datavista_object_storage"]
    now = utcnow()
    with app.app_context():
        pending = StoredObject(
            company_id=first_company,
            created_at=now - timedelta(days=2),
            expires_at=now - timedelta(days=1),
        )
        expired_uploaded = StoredObject(
            company_id=first_company,
            created_at=now - timedelta(days=2),
            expires_at=now - timedelta(days=1),
            verified_content_type="text/csv",
            verified_size_bytes=1,
        )
        db.session.add_all([pending, expired_uploaded])
        db.session.flush()
        expired_uploaded.transition_to("uploaded", at=now - timedelta(days=2))
        stale = StoredObject(
            company_id=second_company,
            created_at=now - timedelta(minutes=20),
            expires_at=now + timedelta(hours=1),
            verified_content_type="text/csv",
            verified_size_bytes=1,
        )
        db.session.add(stale)
        db.session.flush()
        stale.transition_to("uploaded", at=now - timedelta(minutes=20))
        stale.transition_to("processing", at=now - timedelta(minutes=15))
        stale.processing_claim_id = str(uuid4())
        stale.processing_lease_expires_at = now - timedelta(minutes=1)
        db.session.commit()
        pending_id, expired_uploaded_id, stale_id = (
            pending.id,
            expired_uploaded.id,
            stale.id,
        )
        stale_key = stale.object_key
        for item in (pending, expired_uploaded, stale):
            storage.objects[item.object_key] = b"x"

    with app.app_context():
        dry_run = cleanup_temporary_uploads(storage, batch_size=1, dry_run=True)
        assert dry_run["selected"] == 1
        assert len(storage.objects) == 3
        results = cleanup_temporary_uploads(storage, batch_size=10)
        assert results["selected"] == 3
        assert results["deleted"] == 2
        assert results["failed"] == 0
        assert db.session.get(StoredObject, stale_id).lifecycle_status == "uploaded"
        assert db.session.get(StoredObject, pending_id).lifecycle_status == "deleted"
        assert db.session.get(StoredObject, expired_uploaded_id).lifecycle_status == "deleted"
        assert list(storage.objects) == [stale_key]
        assert stale_key.startswith(f"tenants/{second_company}/")


def test_cleanup_batch_is_bounded_across_tenants(app):
    first_id, first_company = _new_user(app)
    second_id, second_company = _new_user(app, company_name="Bounded Tenant")
    storage = app.extensions["datavista_object_storage"]
    now = utcnow()
    with app.app_context():
        objects = []
        for company_id in (first_company, second_company):
            record = StoredObject(
                company_id=company_id,
                created_at=now - timedelta(days=2),
                expires_at=now - timedelta(days=1),
            )
            db.session.add(record)
            objects.append(record)
        db.session.commit()
        for record in objects:
            storage.objects[record.object_key] = b"x"
        object_keys = {record.company_id: record.object_key for record in objects}
        result = cleanup_temporary_uploads(storage, batch_size=1)
        assert result["selected"] == 1
        assert sum(key in storage.objects for key in object_keys.values()) == 1


def test_initiation_rate_limit_is_enforced(app):
    app.config["TEMP_UPLOAD_INITIATE_LIMIT"] = 1
    user_id, company_id = _new_user(app)
    client, headers = _client(app, user_id, company_id)
    assert _initiate(client, headers).status_code == 201
    assert _initiate(client, headers).status_code == 429


def test_validation_rate_limit_prevents_repeated_storage_reads(app):
    app.config["TEMP_UPLOAD_VALIDATE_LIMIT"] = 1
    user_id, company_id = _new_user(app)
    client, headers = _client(app, user_id, company_id)
    upload_id, _, validated = _upload_and_validate(app, client, headers)
    assert validated.status_code == 200

    storage = app.extensions["datavista_object_storage"]
    first_download_count = len(storage.download_limits)
    retry = client.post(
        "/api/uploads/validate",
        json={"upload_id": upload_id},
        headers=headers,
    )

    assert retry.status_code == 429
    assert retry.headers["Retry-After"]
    assert len(storage.download_limits) == first_download_count

    second_initiated = _initiate(client, headers)
    assert second_initiated.status_code == 201
    second_upload_id = second_initiated.get_json()["upload_id"]
    storage.put_latest(_CSV)
    user_retry = client.post(
        "/api/uploads/validate",
        json={"upload_id": second_upload_id},
        headers=headers,
    )
    assert user_retry.status_code == 429
    assert len(storage.download_limits) == first_download_count


def test_validation_rate_limits_are_scoped_to_user_and_tenant(app):
    app.config["TEMP_UPLOAD_VALIDATE_LIMIT"] = 1
    first_id, first_company = _new_user(app)
    first_client, first_headers = _client(app, first_id, first_company)
    assert _upload_and_validate(app, first_client, first_headers)[2].status_code == 200

    second_id, second_company = _new_user(
        app, company_name="Independent Validation Tenant"
    )
    second_client, second_headers = _client(app, second_id, second_company)
    assert _upload_and_validate(app, second_client, second_headers)[2].status_code == 200


def test_validation_rate_limit_has_ip_bucket(app):
    app.config["TEMP_UPLOAD_VALIDATE_LIMIT"] = 1
    for index in range(3):
        user_id, company_id = _new_user(
            app,
            company_name=f"IP Limit Tenant {index}" if index else None,
        )
        client, headers = _client(app, user_id, company_id)
        _, _, validated = _upload_and_validate(app, client, headers)
        assert validated.status_code == 200

    fourth_id, fourth_company = _new_user(app, company_name="Fourth IP Tenant")
    fourth_client, fourth_headers = _client(app, fourth_id, fourth_company)
    _, _, validated = _upload_and_validate(app, fourth_client, fourth_headers)
    assert validated.status_code == 429


def test_deployment_mode_never_uses_legacy_multipart_upload_routes(app):
    app.config["TEMP_UPLOADS_REQUIRED"] = True
    user_id, company_id = _new_user(app)
    client, headers = _client(app, user_id, company_id)

    preview = client.post(
        "/api/datasets/preview",
        data={"file": (io.BytesIO(_CSV), "sales.csv")},
        headers=headers,
        content_type="multipart/form-data",
    )
    imported = client.post(
        "/api/datasets/import",
        data={"file": (io.BytesIO(_CSV), "sales.csv")},
        headers=headers,
        content_type="multipart/form-data",
    )
    assert preview.status_code == 410
    assert imported.status_code == 410
