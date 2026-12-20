"""Lifecycle operations for short-lived, tenant-scoped upload objects."""

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit
from uuid import uuid4

from sqlalchemy import and_, case, or_, select, update
from botocore.exceptions import BotoCoreError, ClientError

from .extensions import db
from .models import StoredObject
from .object_storage import (
    ObjectStorageError,
    ObjectTooLarge,
    PresignedUpload,
    R2ObjectStorage,
)


_LOGGER = logging.getLogger(__name__)
_UPLOAD_CONTENT_TYPES = {
    ".csv": "text/csv",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}
_PROCESSING_LEASE = timedelta(minutes=10)
_PRESIGNED_URL_REPLAY_GRACE = timedelta(minutes=6)
_REPLAY_RECONCILIATION_INTERVAL = timedelta(hours=1)


class TemporaryUploadError(RuntimeError):
    def __init__(self, message, status=400, code="invalid_upload"):
        self.message = message
        self.status = status
        self.code = code
        super().__init__(message)


@dataclass(frozen=True)
class UploadMetadata:
    filename: str
    content_type: str
    declared_size: int


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def validate_upload_metadata(filename, content_type, declared_size, max_bytes):
    from werkzeug.utils import secure_filename

    if not isinstance(filename, str):
        raise TemporaryUploadError("Choose a CSV or .xlsx file with a valid filename.")
    safe_filename = secure_filename(filename)
    if not safe_filename or len(safe_filename) > 255:
        raise TemporaryUploadError("Choose a CSV or .xlsx file with a valid filename.")
    expected_content_type = _UPLOAD_CONTENT_TYPES.get(
        "." + safe_filename.rsplit(".", 1)[-1].lower()
        if "." in safe_filename
        else ""
    )
    if expected_content_type is None:
        raise TemporaryUploadError("Upload a file with the .csv or .xlsx extension.")
    if not isinstance(content_type, str) or content_type.strip().lower() != expected_content_type:
        raise TemporaryUploadError("The declared content type does not match the file type.")
    if (
        isinstance(declared_size, bool)
        or not isinstance(declared_size, int)
        or declared_size < 1
    ):
        raise TemporaryUploadError("The declared file size must be a positive integer.")
    if declared_size > max_bytes:
        raise TemporaryUploadError(
            "Choose a smaller file within the configured maximum file size.", 413,
            "declared_upload_too_large",
        )
    return UploadMetadata(safe_filename, expected_content_type, declared_size)


def presign_bounded_put(storage, object_key, content_type, content_length, max_bytes):
    if (
        isinstance(content_length, bool)
        or not isinstance(content_length, int)
        or not 1 <= content_length <= max_bytes
    ):
        raise ValueError("The signed upload length must be within the permitted limit.")
    if not isinstance(object_key, str) or not object_key:
        raise ValueError("A server-generated object key is required.")
    if not isinstance(content_type, str) or not content_type:
        raise ValueError("A validated content type is required.")

    injected_signer = getattr(storage, "presign_put_bounded", None)
    if callable(injected_signer):
        return injected_signer(object_key, content_type, content_length)
    if not isinstance(storage, R2ObjectStorage):
        raise ObjectStorageError("bounded_presign_unsupported")

    configuration = storage.configuration
    ttl = configuration.upload_url_ttl_seconds
    try:
        url = storage.client.generate_presigned_url(
            "put_object",
            Params={
                "Bucket": configuration.bucket,
                "Key": object_key,
                "ContentType": content_type,
                "ContentLength": content_length,
            },
            ExpiresIn=ttl,
            HttpMethod="PUT",
        )
    except (BotoCoreError, ClientError) as error:
        raise ObjectStorageError("presign_failed") from error

    parsed = urlsplit(url)
    expected_host = urlsplit(configuration.endpoint_url).hostname
    try:
        parsed_port = parsed.port
    except ValueError as error:
        raise ObjectStorageError("unsafe_presigned_url") from error
    if (
        parsed.scheme != "https"
        or parsed.hostname != expected_host
        or parsed_port not in (None, 443)
        or parsed.username is not None
        or parsed.password is not None
        or parsed.fragment
    ):
        raise ObjectStorageError("unsafe_presigned_url")
    return PresignedUpload(
        url=url,
        headers={"Content-Type": content_type},
        expires_at=datetime.now(timezone.utc) + timedelta(seconds=ttl),
    )


def read_bounded_object(storage, object_key, max_bytes):
    """Cross-check HEAD against a bounded GET; neither value is treated as content proof."""
    metadata = storage.head_object(object_key)
    if metadata is None:
        raise TemporaryUploadError(
            "The uploaded file was not found. Start a new upload.", 400,
            "uploaded_object_missing",
        )
    if metadata.size_bytes > max_bytes:
        raise ObjectTooLarge()
    content = storage.download_bounded(object_key, max_bytes)
    if len(content) > max_bytes or len(content) != metadata.size_bytes:
        raise ObjectTooLarge()
    return content


def claim_upload(record_id, company_id):
    """Atomically claim an uploaded row or reclaim an expired processing lease."""
    now = utcnow()
    claim_id = str(uuid4())
    table = StoredObject.__table__
    reclaimable = and_(
        table.c.lifecycle_status == "processing",
        table.c.processing_lease_expires_at.is_not(None),
        table.c.processing_lease_expires_at <= now,
        table.c.expires_at > now,
    )
    claimable = or_(
        and_(
            table.c.lifecycle_status == "uploaded",
            table.c.expires_at > now,
        ),
        reclaimable,
    )
    result = db.session.execute(
        update(table)
        .where(
            table.c.id == record_id,
            table.c.company_id == company_id,
            claimable,
        )
        .values(
            lifecycle_status="processing",
            processing_claim_id=claim_id,
            processing_lease_expires_at=now + _PROCESSING_LEASE,
            processing_attempts=table.c.processing_attempts + 1,
        )
    )
    if result.rowcount != 1:
        db.session.rollback()
        return None, None
    db.session.commit()
    record = db.session.execute(
        select(StoredObject).where(
            StoredObject.id == record_id,
            StoredObject.company_id == company_id,
            StoredObject.processing_claim_id == claim_id,
            StoredObject.lifecycle_status == "processing",
        )
    ).scalar_one()
    return record, claim_id


def release_claim(record_id, claim_id):
    table = StoredObject.__table__
    db.session.execute(
        update(table)
        .where(
            table.c.id == record_id,
            table.c.lifecycle_status == "processing",
            table.c.processing_claim_id == claim_id,
        )
        .values(
            lifecycle_status="uploaded",
            processing_claim_id=None,
            processing_lease_expires_at=None,
        )
    )
    db.session.commit()


def mark_delete_pending(record):
    if record.lifecycle_status == "deleted":
        return
    if record.lifecycle_status != "delete_pending":
        record.transition_to("delete_pending", at=utcnow())
    record.processing_claim_id = None
    record.processing_lease_expires_at = None
    db.session.commit()


def delete_pending_object(record_id, company_id, storage):
    record = db.session.execute(
        select(StoredObject).where(
            StoredObject.id == record_id,
            StoredObject.company_id == company_id,
            StoredObject.lifecycle_status == "delete_pending",
        )
    ).scalar_one_or_none()
    if record is None:
        return True
    try:
        storage.delete_object(record.object_key)
    except ObjectStorageError:
        _LOGGER.warning(
            "temporary_upload_delete_failed",
            extra={"stored_object_id": record.id, "company_id": company_id},
        )
        return False
    table = StoredObject.__table__
    db.session.execute(
        update(table)
        .where(
            table.c.id == record.id,
            table.c.company_id == company_id,
            table.c.lifecycle_status == "delete_pending",
        )
        .values(lifecycle_status="deleted", deleted_at=utcnow())
    )
    db.session.commit()
    _LOGGER.info(
        "temporary_upload_deleted",
        extra={"stored_object_id": record.id, "company_id": company_id},
    )
    return True


def cleanup_temporary_uploads(storage, batch_size=50, dry_run=False, now=None):
    """Clean an at-most-batch-size set of expired or abandoned objects."""
    if isinstance(batch_size, bool) or not isinstance(batch_size, int) or not 1 <= batch_size <= 500:
        raise ValueError("The cleanup batch size must be between 1 and 500.")
    now = now or utcnow()
    eligible = or_(
        and_(
            StoredObject.lifecycle_status.in_(("pending", "uploaded")),
            StoredObject.expires_at <= now,
        ),
        and_(
            StoredObject.lifecycle_status == "processing",
            StoredObject.processing_lease_expires_at.is_not(None),
            StoredObject.processing_lease_expires_at <= now,
        ),
        StoredObject.lifecycle_status.in_(("delete_pending", "failed")),
        and_(
            StoredObject.lifecycle_status == "deleted",
            StoredObject.deleted_at.is_not(None),
            StoredObject.deleted_at <= now - _PRESIGNED_URL_REPLAY_GRACE,
            or_(
                StoredObject.cleanup_reconciled_at.is_(None),
                StoredObject.cleanup_reconciled_at
                <= now - _REPLAY_RECONCILIATION_INTERVAL,
            ),
        ),
    )
    records = db.session.execute(
        select(StoredObject)
        .where(eligible)
        .order_by(
            case((StoredObject.lifecycle_status == "deleted", 0), else_=1),
            case((StoredObject.cleanup_reconciled_at.is_(None), 0), else_=1),
            StoredObject.cleanup_reconciled_at,
            StoredObject.expires_at,
            StoredObject.id,
        )
        .limit(batch_size)
    ).scalars().all()
    results = {"selected": 0, "deleted": 0, "reconciled": 0, "failed": 0}
    for record in records:
        company_id = record.company_id
        results["selected"] += 1
        if dry_run:
            _LOGGER.info(
                "temporary_upload_cleanup_dry_run",
                extra={
                    "stored_object_id": record.id,
                    "company_id": company_id,
                    "lifecycle_status": record.lifecycle_status,
                },
            )
            continue
        if record.lifecycle_status == "deleted":
            try:
                storage.delete_object(record.object_key)
            except ObjectStorageError:
                _LOGGER.warning(
                    "temporary_upload_reconciliation_delete_failed",
                    extra={
                        "stored_object_id": record.id,
                        "company_id": company_id,
                    },
                )
                results["failed"] += 1
                continue
            result = db.session.execute(
                update(StoredObject.__table__)
                .where(
                    StoredObject.id == record.id,
                    StoredObject.company_id == company_id,
                    StoredObject.lifecycle_status == "deleted",
                    or_(
                        StoredObject.cleanup_reconciled_at.is_(None),
                        StoredObject.cleanup_reconciled_at
                        <= now - _REPLAY_RECONCILIATION_INTERVAL,
                    ),
                )
                .values(cleanup_reconciled_at=now)
            )
            db.session.commit()
            if result.rowcount == 1:
                results["reconciled"] += 1
                _LOGGER.info(
                    "temporary_upload_reconciled",
                    extra={
                        "stored_object_id": record.id,
                        "company_id": company_id,
                    },
                )
            continue
        became_delete_pending = record.lifecycle_status == "delete_pending"
        if record.lifecycle_status == "processing":
            next_status = "delete_pending" if record.expires_at <= now else "uploaded"
            result = db.session.execute(
                update(StoredObject.__table__)
                .where(
                    StoredObject.id == record.id,
                    StoredObject.company_id == company_id,
                    StoredObject.lifecycle_status == "processing",
                    StoredObject.processing_claim_id == record.processing_claim_id,
                    StoredObject.processing_lease_expires_at <= now,
                )
                .values(
                    lifecycle_status=next_status,
                    processing_claim_id=None,
                    processing_lease_expires_at=None,
                )
            )
            db.session.commit()
            became_delete_pending = (
                result.rowcount == 1 and next_status == "delete_pending"
            )
        elif record.lifecycle_status in {"pending", "uploaded"}:
            result = db.session.execute(
                update(StoredObject.__table__)
                .where(
                    StoredObject.id == record.id,
                    StoredObject.company_id == company_id,
                    StoredObject.lifecycle_status == record.lifecycle_status,
                    StoredObject.expires_at <= now,
                )
                .values(lifecycle_status="delete_pending")
            )
            db.session.commit()
            became_delete_pending = result.rowcount == 1
        elif record.lifecycle_status == "failed":
            result = db.session.execute(
                update(StoredObject.__table__)
                .where(
                    StoredObject.id == record.id,
                    StoredObject.company_id == company_id,
                    StoredObject.lifecycle_status == "failed",
                )
                .values(lifecycle_status="delete_pending")
            )
            db.session.commit()
            became_delete_pending = result.rowcount == 1
        if became_delete_pending:
            if delete_pending_object(record.id, company_id, storage):
                results["deleted"] += 1
            else:
                results["failed"] += 1
    _LOGGER.info(
        "temporary_upload_cleanup_complete",
        extra={**results, "dry_run": dry_run},
    )
    return results
