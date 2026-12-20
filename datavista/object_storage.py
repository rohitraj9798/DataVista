"""Private S3-compatible storage for temporary uploads."""

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Mapping
from urllib.parse import urlsplit

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from flask import current_app, has_app_context


_ACCOUNT_ID_PATTERN = re.compile(r"[a-f0-9]{32}\Z")
_BUCKET_PATTERN = re.compile(r"[a-z0-9][a-z0-9-]{1,61}[a-z0-9]\Z")
_DEFAULT_UPLOAD_URL_TTL_SECONDS = 300
_MAX_UPLOAD_URL_TTL_SECONDS = 300
_READ_CHUNK_BYTES = 64 * 1024
_NOT_FOUND_CODES = {"404", "NoSuchKey", "NoSuchObject", "NotFound"}


class ObjectStorageError(RuntimeError):
    """A normalized, safe object-storage error."""

    def __init__(self, code="storage_unavailable"):
        self.code = code
        super().__init__("Temporary object storage is unavailable.")


class StorageConfigurationError(ObjectStorageError):
    def __init__(self):
        super().__init__("storage_not_configured")
        self.args = ("Temporary object storage is not configured safely.",)


class ObjectNotFound(ObjectStorageError):
    def __init__(self):
        super().__init__("object_not_found")
        self.args = ("The temporary upload object was not found.",)


class ObjectTooLarge(ObjectStorageError):
    def __init__(self):
        super().__init__("object_too_large")
        self.args = ("The uploaded object exceeds the permitted file size.",)


@dataclass(frozen=True)
class R2Configuration:
    account_id: str
    bucket: str
    access_key_id: str
    secret_access_key: str
    upload_url_ttl_seconds: int = _DEFAULT_UPLOAD_URL_TTL_SECONDS

    @classmethod
    def from_mapping(cls, values: Mapping[str, object]):
        account_id = values.get("DATAVISTA_R2_ACCOUNT_ID")
        bucket = values.get("DATAVISTA_R2_BUCKET")
        access_key_id = values.get("DATAVISTA_R2_ACCESS_KEY_ID")
        secret_access_key = values.get("DATAVISTA_R2_SECRET_ACCESS_KEY")
        ttl_value = values.get(
            "DATAVISTA_R2_UPLOAD_URL_TTL_SECONDS",
            _DEFAULT_UPLOAD_URL_TTL_SECONDS,
        )

        if (
            not isinstance(account_id, str)
            or _ACCOUNT_ID_PATTERN.fullmatch(account_id) is None
            or not isinstance(bucket, str)
            or _BUCKET_PATTERN.fullmatch(bucket) is None
            or not cls._is_safe_credential(access_key_id)
            or not cls._is_safe_credential(secret_access_key)
        ):
            raise StorageConfigurationError()

        try:
            ttl = int(ttl_value)
        except (TypeError, ValueError) as error:
            raise StorageConfigurationError() from error
        if isinstance(ttl_value, bool) or not (
            1 <= ttl <= _MAX_UPLOAD_URL_TTL_SECONDS
        ):
            raise StorageConfigurationError()

        return cls(
            account_id=account_id,
            bucket=bucket,
            access_key_id=access_key_id,
            secret_access_key=secret_access_key,
            upload_url_ttl_seconds=ttl,
        )

    @staticmethod
    def _is_safe_credential(value):
        return (
            isinstance(value, str)
            and bool(value)
            and value == value.strip()
            and not any(ord(character) < 32 or ord(character) == 127 for character in value)
        )

    @property
    def endpoint_url(self):
        return f"https://{self.account_id}.r2.cloudflarestorage.com"

    @property
    def endpoint_origin(self):
        return self.endpoint_url


@dataclass(frozen=True)
class PresignedUpload:
    url: str
    headers: dict[str, str]
    expires_at: datetime


@dataclass(frozen=True)
class ObjectMetadata:
    size_bytes: int
    content_type: str | None


def validated_r2_origin(account_id):
    if account_id is None or account_id == "":
        return None
    if (
        not isinstance(account_id, str)
        or _ACCOUNT_ID_PATTERN.fullmatch(account_id) is None
    ):
        raise StorageConfigurationError()
    return f"https://{account_id}.r2.cloudflarestorage.com"


class R2ObjectStorage:
    """Injectable adapter around the Cloudflare R2 S3-compatible API."""

    def __init__(self, configuration: R2Configuration, client=None):
        self.configuration = configuration
        self.client = client or boto3.client(
            "s3",
            endpoint_url=configuration.endpoint_url,
            region_name="auto",
            aws_access_key_id=configuration.access_key_id,
            aws_secret_access_key=configuration.secret_access_key,
            config=Config(
                signature_version="s3v4",
                s3={"addressing_style": "path"},
                connect_timeout=3,
                read_timeout=10,
                retries={"max_attempts": 2, "mode": "standard"},
            ),
        )

    @classmethod
    def from_mapping(cls, values: Mapping[str, object], client=None):
        return cls(R2Configuration.from_mapping(values), client=client)

    def presign_put(self, object_key, content_type):
        if not isinstance(object_key, str) or not object_key:
            raise ValueError("A server-generated object key is required.")
        if not isinstance(content_type, str) or not content_type:
            raise ValueError("A validated content type is required.")
        ttl = self.configuration.upload_url_ttl_seconds
        try:
            url = self.client.generate_presigned_url(
                "put_object",
                Params={
                    "Bucket": self.configuration.bucket,
                    "Key": object_key,
                    "ContentType": content_type,
                },
                ExpiresIn=ttl,
                HttpMethod="PUT",
            )
        except (BotoCoreError, ClientError) as error:
            raise ObjectStorageError("presign_failed") from error

        parsed = urlsplit(url)
        expected_host = urlsplit(self.configuration.endpoint_url).hostname
        if (
            parsed.scheme != "https"
            or parsed.hostname != expected_host
            or parsed.username is not None
            or parsed.password is not None
        ):
            raise ObjectStorageError("unsafe_presigned_url")
        return PresignedUpload(
            url=url,
            headers={"Content-Type": content_type},
            expires_at=datetime.now(timezone.utc) + timedelta(seconds=ttl),
        )

    def head_object(self, object_key):
        try:
            result = self.client.head_object(
                Bucket=self.configuration.bucket,
                Key=object_key,
            )
        except ClientError as error:
            if self._is_not_found(error):
                return None
            raise ObjectStorageError("head_failed") from error
        except BotoCoreError as error:
            raise ObjectStorageError("head_failed") from error

        size = result.get("ContentLength")
        if isinstance(size, bool) or not isinstance(size, int) or size < 0:
            raise ObjectStorageError("invalid_object_metadata")
        content_type = result.get("ContentType")
        if not isinstance(content_type, str):
            content_type = None
        return ObjectMetadata(size_bytes=size, content_type=content_type)

    def download_bounded(self, object_key, max_bytes):
        if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes < 1:
            raise ValueError("The maximum object size must be a positive integer.")
        try:
            result = self.client.get_object(
                Bucket=self.configuration.bucket,
                Key=object_key,
            )
        except ClientError as error:
            if self._is_not_found(error):
                raise ObjectNotFound() from error
            raise ObjectStorageError("download_failed") from error
        except BotoCoreError as error:
            raise ObjectStorageError("download_failed") from error

        body = result.get("Body")
        if body is None or not callable(getattr(body, "read", None)):
            raise ObjectStorageError("invalid_object_body")

        declared_size = result.get("ContentLength")
        if isinstance(declared_size, int) and not isinstance(declared_size, bool):
            if declared_size > max_bytes:
                body.close()
                raise ObjectTooLarge()

        chunks = []
        total = 0
        try:
            while total <= max_bytes:
                chunk = body.read(min(_READ_CHUNK_BYTES, max_bytes + 1 - total))
                if not chunk:
                    break
                chunks.append(chunk)
                total += len(chunk)
                if total > max_bytes:
                    raise ObjectTooLarge()
        except ObjectTooLarge:
            raise
        except (BotoCoreError, OSError) as error:
            raise ObjectStorageError("download_failed") from error
        finally:
            body.close()
        return b"".join(chunks)

    def delete_object(self, object_key):
        try:
            self.client.delete_object(
                Bucket=self.configuration.bucket,
                Key=object_key,
            )
        except ClientError as error:
            if self._is_not_found(error):
                return
            raise ObjectStorageError("delete_failed") from error
        except BotoCoreError as error:
            raise ObjectStorageError("delete_failed") from error

    @staticmethod
    def _is_not_found(error):
        response = getattr(error, "response", {})
        error_code = response.get("Error", {}).get("Code")
        status = response.get("ResponseMetadata", {}).get("HTTPStatusCode")
        return error_code in _NOT_FOUND_CODES or status == 404


def get_object_storage():
    if not has_app_context():
        raise RuntimeError("Object storage requires an application context.")
    configured = current_app.extensions.get("datavista_object_storage")
    if configured is not None:
        return configured
    configuration = R2Configuration.from_mapping(current_app.config)
    storage = R2ObjectStorage(configuration)
    current_app.extensions["datavista_object_storage"] = storage
    return storage
