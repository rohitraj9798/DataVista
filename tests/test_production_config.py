import secrets
import sys
from unittest.mock import Mock

import pytest
from flask import jsonify, request, session

import datavista
from datavista import create_app
from datavista import database
from scripts import init_db


_ENVIRONMENT_SETTINGS = (
    "DATAVISTA_ENV",
    "DATAVISTA_RESOURCE_ENV",
    "DATAVISTA_UPLOAD_REQUEST_LIMIT_BYTES",
    "SECRET_KEY",
    "DATABASE_URL",
    "VERCEL_ENV",
    "DATAVISTA_R2_ACCOUNT_ID",
    "DATAVISTA_R2_BUCKET",
    "DATAVISTA_R2_ACCESS_KEY_ID",
    "DATAVISTA_R2_SECRET_ACCESS_KEY",
    "DATAVISTA_R2_UPLOAD_URL_TTL_SECONDS",
    "FLASK_DEBUG",
    "SEED_DEMO_DATA",
    "SESSION_COOKIE_SECURE",
    "PROXY_FIX_X_FOR",
    "PROXY_FIX_X_PROTO",
    "PROXY_FIX_X_HOST",
    "PROXY_FIX_X_PORT",
    "AUTH_LOGIN_ACCOUNT_IP_LIMIT",
    "AUTH_LOGIN_IP_LIMIT",
    "AUTH_LOGIN_WINDOW_SECONDS",
    "AUTH_REGISTRATION_LIMIT",
    "AUTH_REGISTRATION_WINDOW_SECONDS",
    "AUTH_INVITATION_CREATE_LIMIT",
    "AUTH_INVITATION_IP_LIMIT",
    "AUTH_INVITATION_ACCEPT_LIMIT",
    "AUTH_INVITATION_WINDOW_SECONDS",
    "TEMP_UPLOAD_INITIATE_LIMIT",
    "TEMP_UPLOAD_RATE_WINDOW_SECONDS",
    "TEMP_UPLOAD_VALIDATE_LIMIT",
)


def _isolate_environment(monkeypatch, environment):
    monkeypatch.setattr(datavista, "load_dotenv", lambda: None)
    for name in _ENVIRONMENT_SETTINGS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("DATAVISTA_ENV", environment)
    monkeypatch.setenv("DATABASE_URL", "sqlite://")


def _valid_secret():
    return secrets.token_urlsafe(48)


def test_production_requires_environment_secret(monkeypatch):
    _isolate_environment(monkeypatch, "production")
    monkeypatch.setenv("SECRET_KEY", "")

    with pytest.raises(RuntimeError, match="Production requires a strong SECRET_KEY"):
        create_app()


@pytest.mark.parametrize(
    "secret",
    [
        "short",
        "x" * 64,
        "0123456789abcdef" * 4,
        "change-me",
    ],
)
def test_production_rejects_weak_secret(monkeypatch, secret):
    _isolate_environment(monkeypatch, "production")
    monkeypatch.setenv("SECRET_KEY", secret)

    with pytest.raises(RuntimeError, match="Production requires a strong SECRET_KEY"):
        create_app()


def test_valid_production_secret_and_secure_defaults(monkeypatch):
    _isolate_environment(monkeypatch, "production")
    secret_key = _valid_secret()
    monkeypatch.setenv("SECRET_KEY", secret_key)

    app = create_app()

    assert app.config["SECRET_KEY"] == secret_key
    assert app.config["DEBUG"] is False
    assert app.config["SEED_DEMO_DATA"] is False
    assert app.config["SESSION_COOKIE_SECURE"] is True
    assert app.config["SESSION_COOKIE_HTTPONLY"] is True
    assert app.config["SESSION_COOKIE_SAMESITE"] == "Lax"
    assert app.config["AUTO_INIT_DB"] is False


def test_preview_requires_a_strong_secret(monkeypatch):
    _isolate_vercel_environment(
        monkeypatch, "preview", "postgresql+psycopg://localhost/datavista_preview"
    )
    monkeypatch.setenv("SECRET_KEY", "short")

    with pytest.raises(
        RuntimeError, match="Vercel Preview requires a strong SECRET_KEY"
    ):
        create_app()


@pytest.mark.parametrize(
    "secret",
    [
        "abcdefghijklmnopqrstuvwx" * 3,
        "password-password-password-password-password-password-password",
    ],
)
def test_production_rejects_predictable_repeating_secrets(monkeypatch, secret):
    _isolate_environment(monkeypatch, "production")
    monkeypatch.setenv("SECRET_KEY", secret)

    with pytest.raises(RuntimeError, match="Production requires a strong SECRET_KEY"):
        create_app()


def test_preview_forces_secure_settings_even_if_overridden(monkeypatch):
    _isolate_vercel_environment(
        monkeypatch, "preview", "postgresql+psycopg://localhost/datavista_preview"
    )
    secret_key = _valid_secret()
    monkeypatch.setenv("SECRET_KEY", secret_key)
    monkeypatch.setenv("FLASK_DEBUG", "true")
    monkeypatch.setenv("SEED_DEMO_DATA", "true")
    monkeypatch.setenv("SESSION_COOKIE_SECURE", "false")

    app = create_app(
        {
            "DEBUG": True,
            "SEED_DEMO_DATA": True,
            "SESSION_COOKIE_SECURE": False,
            "AUTO_INIT_DB": True,
            "DATAVISTA_ENV": "development",
            "DATAVISTA_RESOURCE_ENV": "development",
        }
    )

    assert app.config["DATAVISTA_ENV"] == "preview"
    assert app.config["DATAVISTA_RESOURCE_ENV"] == "preview"
    assert app.config["DEBUG"] is False
    assert app.config["SEED_DEMO_DATA"] is False
    assert app.config["SESSION_COOKIE_SECURE"] is True
    assert app.config["AUTO_INIT_DB"] is False


@pytest.mark.parametrize("vercel_environment", ("preview", "production"))
@pytest.mark.parametrize(
    ("name", "message"),
    [
        ("DATAVISTA_ENV", None),
        ("DATAVISTA_RESOURCE_ENV", None),
    ],
)
def test_vercel_deployments_infer_environment_markers(
    monkeypatch, vercel_environment, name, message
):
    _isolate_vercel_environment(
        monkeypatch,
        vercel_environment,
        f"postgresql+psycopg://localhost/datavista_{vercel_environment}",
    )
    monkeypatch.delenv(name, raising=False)
    app = create_app()
    assert app.config["DATAVISTA_ENV"] == vercel_environment
    assert app.config["DATAVISTA_RESOURCE_ENV"] == vercel_environment


@pytest.mark.parametrize("vercel_environment", ("preview", "production"))
def test_vercel_deployment_rejects_environment_marker_mismatches(
    monkeypatch, vercel_environment
):
    opposite_environment = (
        "production" if vercel_environment == "preview" else "preview"
    )
    _isolate_vercel_environment(
        monkeypatch,
        vercel_environment,
        f"postgresql+psycopg://localhost/datavista_{vercel_environment}",
    )
    monkeypatch.setenv("DATAVISTA_ENV", opposite_environment)
    with pytest.raises(RuntimeError, match="DATAVISTA_ENV must match VERCEL_ENV"):
        create_app()

    monkeypatch.setenv("DATAVISTA_ENV", vercel_environment)
    monkeypatch.setenv("DATAVISTA_RESOURCE_ENV", opposite_environment)
    with pytest.raises(
        RuntimeError, match="DATAVISTA_RESOURCE_ENV must match VERCEL_ENV"
    ):
        create_app()


def test_csp_allows_only_the_validated_r2_endpoint(monkeypatch):
    _isolate_environment(monkeypatch, "development")
    monkeypatch.setenv("DATAVISTA_R2_ACCOUNT_ID", "0123456789abcdef0123456789abcdef")
    monkeypatch.setenv("DATAVISTA_R2_BUCKET", "datavista-private")
    monkeypatch.setenv("DATAVISTA_R2_ACCESS_KEY_ID", "fake-access-key")
    monkeypatch.setenv("DATAVISTA_R2_SECRET_ACCESS_KEY", "fake-secret-value")
    app = create_app()

    response = app.test_client().get("/")
    policy = response.headers["Content-Security-Policy"]
    assert (
        "connect-src 'self' "
        "https://0123456789abcdef0123456789abcdef.r2.cloudflarestorage.com"
    ) in policy
    assert "*" not in policy


def test_production_forces_safe_settings_even_if_overridden(monkeypatch):
    _isolate_environment(monkeypatch, "production")
    secret_key = _valid_secret()
    monkeypatch.setenv("SECRET_KEY", secret_key)
    monkeypatch.setenv("FLASK_DEBUG", "true")
    monkeypatch.setenv("SEED_DEMO_DATA", "true")
    monkeypatch.setenv("SESSION_COOKIE_SECURE", "false")
    initialize = Mock()
    monkeypatch.setattr(database, "initialize_database", initialize)

    app = create_app(
        {
            "DEBUG": True,
            "SEED_DEMO_DATA": True,
            "SESSION_COOKIE_SECURE": False,
            "AUTO_INIT_DB": True,
        }
    )

    assert app.config["DEBUG"] is False
    assert app.config["SEED_DEMO_DATA"] is False
    assert app.config["SESSION_COOKIE_SECURE"] is True
    assert app.config["AUTO_INIT_DB"] is False
    initialize.assert_not_called()


def test_production_cookie_flags_and_trusted_https_proxy(monkeypatch):
    _isolate_environment(monkeypatch, "production")
    monkeypatch.setenv("SECRET_KEY", _valid_secret())
    monkeypatch.setenv("PROXY_FIX_X_PROTO", "1")
    monkeypatch.setenv("PROXY_FIX_X_HOST", "1")
    app = create_app()

    @app.get("/_test/session")
    def create_test_session():
        session["configured"] = True
        return jsonify(secure=request.is_secure, host=request.host)

    response = app.test_client().get(
        "/_test/session",
        headers={
            "X-Forwarded-Proto": "https",
            "X-Forwarded-Host": "datavista.example",
        },
    )

    cookie = response.headers["Set-Cookie"]
    assert response.get_json() == {"secure": True, "host": "datavista.example"}
    assert "Secure" in cookie
    assert "HttpOnly" in cookie
    assert "SameSite=Lax" in cookie


def test_development_configuration_remains_usable(monkeypatch):
    _isolate_environment(monkeypatch, "development")
    monkeypatch.setenv("SECRET_KEY", "")
    monkeypatch.setenv("FLASK_DEBUG", "true")
    app = create_app()

    assert app.config["DATAVISTA_ENV"] == "development"
    assert app.config["SECRET_KEY"]
    assert app.config["DEBUG"] is True
    assert app.config["SEED_DEMO_DATA"] is False
    assert app.config["SESSION_COOKIE_HTTPONLY"] is True
    assert app.config["SESSION_COOKIE_SAMESITE"] == "Lax"
    assert app.config["SESSION_COOKIE_SECURE"] is False
    assert app.config["AUTO_INIT_DB"] is False


def test_local_development_defaults_to_sqlite_and_creates_instance_directory(
    monkeypatch, tmp_path
):
    _isolate_environment(monkeypatch, "development")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    instance_path = tmp_path / "instance"
    assert not instance_path.exists()

    flask_factory = datavista.Flask

    def create_flask_app(*args, **kwargs):
        kwargs["instance_path"] = str(instance_path)
        return flask_factory(*args, **kwargs)

    monkeypatch.setattr(datavista, "Flask", create_flask_app)

    app = create_app()

    assert app.config["SQLALCHEMY_DATABASE_URI"] == "sqlite:///datavista.db"
    assert app.instance_path == str(instance_path)
    assert instance_path.is_dir()
    assert app.config["MAX_CONTENT_LENGTH"] == 10 * 1024 * 1024
    assert app.config["UPLOAD_MAX_FILE_BYTES"] == 10 * 1024 * 1024 - 64 * 1024


@pytest.mark.parametrize(
    ("vercel_environment", "expected_request_limit"),
    [
        ("preview", 4 * 1024 * 1024),
        ("production", 4 * 1024 * 1024),
    ],
)
def test_vercel_upload_request_limit_is_conservative_and_explicit(
    monkeypatch, vercel_environment, expected_request_limit
):
    _isolate_vercel_environment(
        monkeypatch,
        vercel_environment,
        "postgresql+psycopg://localhost/datavista_test",
    )

    app = create_app()

    assert app.config["MAX_CONTENT_LENGTH"] == expected_request_limit
    assert app.config["MAX_CONTENT_LENGTH"] < 4_500_000
    assert app.config["UPLOAD_MULTIPART_OVERHEAD_BYTES"] == 64 * 1024
    assert app.config["UPLOAD_MAX_FILE_BYTES"] == expected_request_limit - 64 * 1024


def test_upload_request_limit_can_only_be_lowered(monkeypatch):
    _isolate_vercel_environment(
        monkeypatch,
        "preview",
        "postgresql+psycopg://localhost/datavista_test",
    )
    monkeypatch.setenv("DATAVISTA_UPLOAD_REQUEST_LIMIT_BYTES", str(3 * 1024 * 1024))

    app = create_app()

    assert app.config["MAX_CONTENT_LENGTH"] == 3 * 1024 * 1024
    monkeypatch.setenv("DATAVISTA_UPLOAD_REQUEST_LIMIT_BYTES", str(5 * 1024 * 1024))
    with pytest.raises(RuntimeError, match="DATAVISTA_UPLOAD_REQUEST_LIMIT_BYTES"):
        create_app()


@pytest.mark.parametrize("vercel_environment", ["preview", "production"])
@pytest.mark.parametrize(
    ("test_config", "message"),
    [
        (
            {"MAX_CONTENT_LENGTH": 5 * 1024 * 1024},
            "MAX_CONTENT_LENGTH cannot exceed",
        ),
        (
            {"UPLOAD_MAX_FILE_BYTES": 4 * 1024 * 1024},
            "UPLOAD_MAX_FILE_BYTES cannot exceed",
        ),
        (
            {"UPLOAD_MULTIPART_OVERHEAD_BYTES": 1},
            "UPLOAD_MULTIPART_OVERHEAD_BYTES cannot be changed",
        ),
        (
            {
                "MAX_CONTENT_LENGTH": 3 * 1024 * 1024,
                "UPLOAD_MAX_FILE_BYTES": 3 * 1024 * 1024,
            },
            "UPLOAD_MAX_FILE_BYTES cannot exceed",
        ),
    ],
)
def test_vercel_factory_rejects_unsafe_upload_overrides(
    monkeypatch, vercel_environment, test_config, message
):
    _isolate_vercel_environment(
        monkeypatch,
        vercel_environment,
        "postgresql+psycopg://localhost/datavista_test",
    )

    with pytest.raises(RuntimeError, match=message):
        create_app(test_config)


@pytest.mark.parametrize("vercel_environment", ["preview", "production"])
def test_vercel_factory_allows_lower_upload_limits(monkeypatch, vercel_environment):
    _isolate_vercel_environment(
        monkeypatch,
        vercel_environment,
        "postgresql+psycopg://localhost/datavista_test",
    )

    lower_request_limit = 3 * 1024 * 1024
    request_limited_app = create_app(
        {"MAX_CONTENT_LENGTH": lower_request_limit}
    )
    assert request_limited_app.config["MAX_CONTENT_LENGTH"] == lower_request_limit
    assert (
        request_limited_app.config["UPLOAD_MAX_FILE_BYTES"]
        == lower_request_limit - 64 * 1024
    )

    lower_file_limit = 2 * 1024 * 1024
    file_limited_app = create_app({"UPLOAD_MAX_FILE_BYTES": lower_file_limit})
    assert file_limited_app.config["MAX_CONTENT_LENGTH"] == 4 * 1024 * 1024
    assert file_limited_app.config["UPLOAD_MAX_FILE_BYTES"] == lower_file_limit


def test_test_configuration_can_override_database_url(monkeypatch):
    _isolate_environment(monkeypatch, "test")

    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test-configuration-secret",
            "SQLALCHEMY_DATABASE_URI": "sqlite://",
        }
    )

    assert app.config["SQLALCHEMY_DATABASE_URI"] == "sqlite://"


def _isolate_vercel_environment(monkeypatch, vercel_environment, database_url=None):
    _isolate_environment(monkeypatch, vercel_environment)
    monkeypatch.setenv("VERCEL_ENV", vercel_environment)
    monkeypatch.setenv("DATAVISTA_RESOURCE_ENV", vercel_environment)
    monkeypatch.setenv("SECRET_KEY", _valid_secret())
    monkeypatch.setenv("DATAVISTA_R2_ACCOUNT_ID", "0123456789abcdef0123456789abcdef")
    monkeypatch.setenv("DATAVISTA_R2_BUCKET", "datavista-test-bucket")
    monkeypatch.setenv("DATAVISTA_R2_ACCESS_KEY_ID", "TESTACCESSKEYID")
    monkeypatch.setenv(
        "DATAVISTA_R2_SECRET_ACCESS_KEY", "not-a-real-test-secret-value"
    )
    if database_url is None:
        monkeypatch.delenv("DATABASE_URL", raising=False)
    else:
        monkeypatch.setenv("DATABASE_URL", database_url)


@pytest.mark.parametrize("vercel_environment", ["production", "preview"])
def test_vercel_deployments_defer_missing_r2_configuration(
    monkeypatch, vercel_environment
):
    _isolate_vercel_environment(
        monkeypatch, vercel_environment, "postgresql+psycopg://localhost/test"
    )
    monkeypatch.delenv("DATAVISTA_R2_SECRET_ACCESS_KEY")

    app = create_app()
    assert app.config["DATAVISTA_R2_ENDPOINT_ORIGIN"] is None
    assert app.config["TEMP_UPLOADS_REQUIRED"] is True


@pytest.mark.parametrize("vercel_environment", ["production", "preview"])
def test_vercel_deployments_require_explicit_database_url(
    monkeypatch, vercel_environment
):
    _isolate_vercel_environment(monkeypatch, vercel_environment)

    with pytest.raises(
        RuntimeError,
        match="Vercel deployments require DATABASE_URL configured for PostgreSQL",
    ):
        create_app()


@pytest.mark.parametrize("vercel_environment", ["production", "preview"])
def test_vercel_deployments_reject_sqlite_database_url(
    monkeypatch, vercel_environment
):
    _isolate_vercel_environment(monkeypatch, vercel_environment, "sqlite://")

    with pytest.raises(
        RuntimeError,
        match="Vercel DATABASE_URL must use PostgreSQL with Psycopg 3",
    ):
        create_app()


@pytest.mark.parametrize("vercel_environment", ["production", "preview"])
def test_vercel_deployments_reject_unsupported_postgresql_driver(
    monkeypatch, vercel_environment
):
    _isolate_vercel_environment(
        monkeypatch,
        vercel_environment,
        "postgresql+psycopg2://localhost/datavista_test",
    )

    with pytest.raises(RuntimeError, match="must use the Psycopg 3 driver"):
        create_app()


@pytest.mark.parametrize(
    ("vercel_environment", "database_name"),
    [
        ("production", "datavista_production"),
        ("preview", "datavista_preview"),
    ],
)
def test_vercel_deployments_accept_environment_specific_postgresql_without_connecting(
    monkeypatch, vercel_environment, database_name
):
    from sqlalchemy.engine import Engine

    _isolate_vercel_environment(
        monkeypatch,
        vercel_environment,
        f"postgresql+psycopg://localhost/{database_name}",
    )
    monkeypatch.setattr(
        Engine,
        "connect",
        lambda *args, **kwargs: pytest.fail(
            "Application startup connected to a database."
        ),
    )

    app = create_app()

    assert app.config["SQLALCHEMY_DATABASE_URI"] == (
        f"postgresql+psycopg://localhost/{database_name}"
    )


@pytest.mark.parametrize("vercel_environment", ["production", "preview"])
def test_vercel_deployments_do_not_create_instance_directory(
    monkeypatch, vercel_environment
):
    _isolate_vercel_environment(
        monkeypatch,
        vercel_environment,
        "postgresql+psycopg://localhost/datavista_test",
    )
    monkeypatch.setattr(
        datavista.os,
        "makedirs",
        lambda *args, **kwargs: pytest.fail(
            "Application startup attempted to create a runtime directory."
        ),
    )

    app = create_app()

    assert app.config["SQLALCHEMY_DATABASE_URI"].startswith(
        "postgresql+psycopg://"
    )


def test_web_worker_does_not_initialize_database_automatically(monkeypatch):
    _isolate_environment(monkeypatch, "development")
    initialize = Mock()
    monkeypatch.setattr(database, "initialize_database", initialize)

    app = create_app()

    assert app.config["AUTO_INIT_DB"] is False
    initialize.assert_not_called()


def test_explicit_database_initialization_remains_available(monkeypatch):
    _isolate_environment(monkeypatch, "development")
    initialize = Mock()
    monkeypatch.setattr(database, "initialize_database", initialize)

    app = create_app({"AUTO_INIT_DB": True, "SEED_DEMO_DATA": True})

    assert app.config["AUTO_INIT_DB"] is True
    initialize.assert_called_once_with(seed_demo=True)


def test_production_init_command_does_not_seed_demo_data(monkeypatch):
    _isolate_environment(monkeypatch, "production")
    monkeypatch.setenv("SECRET_KEY", _valid_secret())
    initialize = Mock()
    monkeypatch.setattr(init_db, "initialize_database", initialize)
    monkeypatch.setattr(sys, "argv", ["scripts.init_db"])

    init_db.main()

    initialize.assert_called_once_with(seed_demo=False)


def test_production_init_command_rejects_demo_seeding(monkeypatch):
    _isolate_environment(monkeypatch, "production")
    monkeypatch.setenv("SECRET_KEY", _valid_secret())
    initialize = Mock()
    monkeypatch.setattr(init_db, "initialize_database", initialize)
    monkeypatch.setattr(sys, "argv", ["scripts.init_db", "--seed-demo"])

    with pytest.raises(SystemExit):
        init_db.main()

    initialize.assert_not_called()


def test_preview_init_command_rejects_demo_seeding(monkeypatch):
    _isolate_vercel_environment(
        monkeypatch,
        "preview",
        "postgresql+psycopg://localhost/datavista_preview",
    )
    initialize = Mock()
    monkeypatch.setattr(init_db, "initialize_database", initialize)
    monkeypatch.setattr(sys, "argv", ["scripts.init_db", "--seed-demo"])

    with pytest.raises(SystemExit):
        init_db.main()

    initialize.assert_not_called()


def test_authentication_rate_limits_are_configurable_from_environment(monkeypatch):
    _isolate_environment(monkeypatch, "test")
    monkeypatch.setenv("AUTH_LOGIN_ACCOUNT_IP_LIMIT", "7")
    monkeypatch.setenv("AUTH_LOGIN_IP_LIMIT", "25")
    monkeypatch.setenv("AUTH_LOGIN_WINDOW_SECONDS", "600")

    app = create_app({"AUTO_INIT_DB": False})

    assert app.config["AUTH_LOGIN_ACCOUNT_IP_LIMIT"] == 7
    assert app.config["AUTH_LOGIN_IP_LIMIT"] == 25
    assert app.config["AUTH_LOGIN_WINDOW_SECONDS"] == 600


def test_upload_validation_rate_limit_is_configurable_and_bounded(monkeypatch):
    _isolate_environment(monkeypatch, "test")
    monkeypatch.setenv("TEMP_UPLOAD_VALIDATE_LIMIT", "8")

    app = create_app({"AUTO_INIT_DB": False})

    assert app.config["TEMP_UPLOAD_VALIDATE_LIMIT"] == 8
    monkeypatch.setenv("TEMP_UPLOAD_VALIDATE_LIMIT", "101")
    with pytest.raises(RuntimeError, match="TEMP_UPLOAD_VALIDATE_LIMIT"):
        create_app({"AUTO_INIT_DB": False})


def test_invalid_authentication_rate_limit_configuration_fails_safely(monkeypatch):
    _isolate_environment(monkeypatch, "test")
    monkeypatch.setenv("AUTH_REGISTRATION_LIMIT", "0")

    with pytest.raises(RuntimeError, match="AUTH_REGISTRATION_LIMIT"):
        create_app()
