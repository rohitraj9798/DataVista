from io import BytesIO
from urllib.parse import parse_qs, urlsplit

import pytest
from botocore.exceptions import EndpointConnectionError

from datavista.object_storage import (
    ObjectStorageError,
    ObjectTooLarge,
    R2Configuration,
    R2ObjectStorage,
    StorageConfigurationError,
)
from datavista.temporary_uploads import presign_bounded_put


_VALID_SETTINGS = {
    "DATAVISTA_R2_ACCOUNT_ID": "0123456789abcdef0123456789abcdef",
    "DATAVISTA_R2_BUCKET": "datavista-private",
    "DATAVISTA_R2_ACCESS_KEY_ID": "test-access-key",
    "DATAVISTA_R2_SECRET_ACCESS_KEY": "test-secret",
}


class FakeBody(BytesIO):
    def __init__(self, value):
        super().__init__(value)
        self.read_sizes = []

    def read(self, size=-1):
        self.read_sizes.append(size)
        return super().read(size)


class FakeS3:
    def __init__(self, content=b"", reported_size=None):
        self.content = content
        self.reported_size = reported_size
        self.params = None
        self.body = None

    def generate_presigned_url(self, operation, Params, ExpiresIn, HttpMethod):
        self.params = (operation, Params, ExpiresIn, HttpMethod)
        return (
            "https://0123456789abcdef0123456789abcdef."
            "r2.cloudflarestorage.com/datavista-private/key?signature=fake"
        )

    def get_object(self, **kwargs):
        self.body = FakeBody(self.content)
        size = len(self.content) if self.reported_size is None else self.reported_size
        return {"Body": self.body, "ContentLength": size}


def test_r2_configuration_rejects_missing_or_unsafe_values_without_echoing_secrets():
    with pytest.raises(StorageConfigurationError) as missing:
        R2Configuration.from_mapping({})
    assert "secret" not in str(missing.value).lower()

    invalid_settings = (
        {**_VALID_SETTINGS, "DATAVISTA_R2_ACCOUNT_ID": "not-an-account"},
        {**_VALID_SETTINGS, "DATAVISTA_R2_BUCKET": "Bad_Bucket"},
        {**_VALID_SETTINGS, "DATAVISTA_R2_ACCESS_KEY_ID": "key\nsecret"},
        {**_VALID_SETTINGS, "DATAVISTA_R2_SECRET_ACCESS_KEY": ""},
        {**_VALID_SETTINGS, "DATAVISTA_R2_UPLOAD_URL_TTL_SECONDS": "301"},
    )
    for settings in invalid_settings:
        with pytest.raises(StorageConfigurationError):
            R2Configuration.from_mapping(settings)


def test_presigned_put_ttl_is_bounded_and_signs_only_the_configured_private_bucket():
    client = FakeS3()
    storage = R2ObjectStorage.from_mapping(_VALID_SETTINGS, client=client)
    presigned = storage.presign_put(
        "tenants/1/temporary-uploads/0123456789abcdef0123456789abcdef",
        "text/csv",
    )

    operation, params, ttl, method = client.params
    assert operation == "put_object"
    assert params["Bucket"] == _VALID_SETTINGS["DATAVISTA_R2_BUCKET"]
    assert params["ContentType"] == "text/csv"
    assert params["Key"].startswith("tenants/1/")
    assert ttl == 300
    assert method == "PUT"
    assert presigned.headers == {"Content-Type": "text/csv"}
    assert "test-secret" not in presigned.url

    custom = R2Configuration.from_mapping(
        {**_VALID_SETTINGS, "DATAVISTA_R2_UPLOAD_URL_TTL_SECONDS": "45"}
    )
    assert custom.upload_url_ttl_seconds == 45


def test_bounded_presigned_put_signs_the_exact_declared_length():
    client = FakeS3()
    storage = R2ObjectStorage.from_mapping(_VALID_SETTINGS, client=client)
    signed = presign_bounded_put(
        storage,
        "tenants/1/temporary-uploads/0123456789abcdef0123456789abcdef",
        "text/csv",
        123,
        200,
    )

    assert client.params[1]["ContentLength"] == 123
    assert signed.headers == {"Content-Type": "text/csv"}
    assert "test-secret" not in signed.url

    botocore_storage = R2ObjectStorage.from_mapping(_VALID_SETTINGS)
    botocore_signed = presign_bounded_put(
        botocore_storage,
        "tenants/1/temporary-uploads/0123456789abcdef0123456789abcdef",
        "text/csv",
        123,
        200,
    )
    signed_headers = parse_qs(urlsplit(botocore_signed.url).query)[
        "X-Amz-SignedHeaders"
    ][0]
    assert "content-length" in signed_headers.split(";")
    assert "test-secret" not in botocore_signed.url

    with pytest.raises(ValueError):
        presign_bounded_put(
            storage,
            "tenants/1/temporary-uploads/0123456789abcdef0123456789abcdef",
            "text/csv",
            201,
            200,
        )


def test_bounded_download_reads_at_most_the_limit_plus_one_byte():
    client = FakeS3(b"123456789", reported_size=4)
    storage = R2ObjectStorage.from_mapping(_VALID_SETTINGS, client=client)

    with pytest.raises(ObjectTooLarge):
        storage.download_bounded("tenant/key", 4)

    assert sum(client.body.read_sizes) == 5
    assert client.body.closed


def test_storage_provider_errors_are_normalized_without_provider_details():
    class FailedClient:
        def generate_presigned_url(self, *args, **kwargs):
            raise EndpointConnectionError(endpoint_url="https://private.example")

    storage = R2ObjectStorage.from_mapping(_VALID_SETTINGS, client=FailedClient())
    with pytest.raises(ObjectStorageError) as error:
        storage.presign_put("tenant/key", "text/csv")
    assert "private.example" not in str(error.value)
