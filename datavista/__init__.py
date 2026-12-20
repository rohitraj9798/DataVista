"""Application factory and Flask configuration for DataVista."""

import math
import os
import secrets
from datetime import timedelta

from dotenv import load_dotenv
from flask import Flask, g, jsonify, render_template, request
from flask_wtf.csrf import CSRFError
from sqlalchemy import event, text
from sqlalchemy.engine import make_url
from werkzeug.exceptions import HTTPException
from werkzeug.middleware.proxy_fix import ProxyFix

from .extensions import csrf, db
from .database_config import engine_options_for_database, normalize_database_url


_TRUE_VALUES = {"1", "true", "yes", "on"}
_LOCAL_UPLOAD_REQUEST_LIMIT = 10 * 1024 * 1024
_VERCEL_UPLOAD_REQUEST_LIMIT = 4 * 1024 * 1024
_UPLOAD_MULTIPART_OVERHEAD = 64 * 1024
_PROXY_HOP_SETTINGS = (
    "PROXY_FIX_X_FOR",
    "PROXY_FIX_X_PROTO",
    "PROXY_FIX_X_HOST",
    "PROXY_FIX_X_PORT",
)


def _environment_bool(name, default):
    value = os.environ.get(name)
    if value is None:
        return default
    normalized = value.strip().lower()
    if normalized not in _TRUE_VALUES | {"0", "false", "no", "off"}:
        raise RuntimeError(f"{name} must be set to a boolean value.")
    return normalized in _TRUE_VALUES


def _proxy_hop_count(name):
    value = os.environ.get(name, "0")
    try:
        count = int(value)
    except ValueError as error:
        raise RuntimeError(f"{name} must be an integer between 0 and 10.") from error
    if not 0 <= count <= 10:
        raise RuntimeError(f"{name} must be an integer between 0 and 10.")
    return count


def _environment_int(name, default, minimum, maximum):
    value = os.environ.get(name)
    if value is None:
        return default
    try:
        parsed = int(value)
    except ValueError as error:
        raise RuntimeError(
            f"{name} must be an integer between {minimum} and {maximum}."
        ) from error
    if not minimum <= parsed <= maximum:
        raise RuntimeError(
            f"{name} must be an integer between {minimum} and {maximum}."
        )
    return parsed


def _upload_request_limit(is_vercel_deployment):
    default = (
        _VERCEL_UPLOAD_REQUEST_LIMIT
        if is_vercel_deployment
        else _LOCAL_UPLOAD_REQUEST_LIMIT
    )
    maximum = default
    return _environment_int(
        "DATAVISTA_UPLOAD_REQUEST_LIMIT_BYTES",
        default,
        _UPLOAD_MULTIPART_OVERHEAD + 1,
        maximum,
    )


def _validate_vercel_upload_config(app, request_limit):
    configured_request_limit = app.config["MAX_CONTENT_LENGTH"]
    configured_file_limit = app.config["UPLOAD_MAX_FILE_BYTES"]
    configured_overhead = app.config["UPLOAD_MULTIPART_OVERHEAD_BYTES"]

    if configured_overhead != _UPLOAD_MULTIPART_OVERHEAD:
        raise RuntimeError(
            "Vercel UPLOAD_MULTIPART_OVERHEAD_BYTES cannot be changed."
        )
    if (
        isinstance(configured_request_limit, bool)
        or not isinstance(configured_request_limit, int)
        or configured_request_limit <= _UPLOAD_MULTIPART_OVERHEAD
    ):
        raise RuntimeError(
            "Vercel MAX_CONTENT_LENGTH must be an integer greater than the "
            "multipart overhead."
        )
    if configured_request_limit > request_limit:
        raise RuntimeError(
            "Vercel MAX_CONTENT_LENGTH cannot exceed the configured request limit."
        )
    if (
        isinstance(configured_file_limit, bool)
        or not isinstance(configured_file_limit, int)
        or configured_file_limit < 1
    ):
        raise RuntimeError(
            "Vercel UPLOAD_MAX_FILE_BYTES must be a positive integer."
        )

    maximum_file_limit = configured_request_limit - _UPLOAD_MULTIPART_OVERHEAD
    if configured_file_limit > maximum_file_limit:
        default_file_limit = request_limit - _UPLOAD_MULTIPART_OVERHEAD
        if (
            configured_request_limit < request_limit
            and configured_file_limit == default_file_limit
        ):
            configured_file_limit = maximum_file_limit
        else:
            raise RuntimeError(
                "Vercel UPLOAD_MAX_FILE_BYTES cannot exceed "
                "MAX_CONTENT_LENGTH minus multipart overhead."
            )
    app.config["UPLOAD_MAX_FILE_BYTES"] = configured_file_limit


def _is_strong_production_secret(value):
    if not isinstance(value, str) or len(value) < 64:
        return False
    if len(set(value)) < 24 or any(character.isspace() for character in value):
        return False
    for period in range(1, len(value) // 2 + 1):
        if len(value) % period == 0 and value == value[:period] * (
            len(value) // period
        ):
            return False
    frequencies = {}
    for character in value:
        frequencies[character] = frequencies.get(character, 0) + 1
    entropy = -sum(
        (count / len(value)) * math.log2(count / len(value))
        for count in frequencies.values()
    )
    if entropy < 4.5:
        return False
    return value.strip().lower() not in {
        "change-me",
        "changeme",
        "development-secret",
        "your-secret-key",
    }


def create_app(test_config=None):
    load_dotenv()
    configured_environment = os.environ.get("DATAVISTA_ENV")
    vercel_environment = os.environ.get("VERCEL_ENV", "").strip().lower()
    if vercel_environment not in {"", "development", "preview", "production"}:
        raise RuntimeError(
            "VERCEL_ENV must identify a supported deployment environment."
        )
    if configured_environment is None:
        if vercel_environment in {"preview", "production"}:
            raise RuntimeError(
                "Vercel Preview and Production require explicit DATAVISTA_ENV configuration."
            )
        environment = "development"
    else:
        environment = configured_environment.strip().lower()
    if environment not in {"development", "preview", "production", "test"}:
        raise RuntimeError(
            "DATAVISTA_ENV must be one of: development, preview, production, or test."
        )
    is_vercel_deployment = vercel_environment in {"production", "preview"}
    if vercel_environment and environment != vercel_environment:
        raise RuntimeError(
            "DATAVISTA_ENV must match VERCEL_ENV for the selected deployment."
        )
    if environment == "preview" and not is_vercel_deployment:
        raise RuntimeError("DATAVISTA_ENV=preview requires VERCEL_ENV=preview.")
    is_production = environment == "production"
    is_secure_deployment = is_production or (
        is_vercel_deployment and environment == "preview"
    )
    resource_environment = os.environ.get(
        "DATAVISTA_RESOURCE_ENV", ""
    ).strip().lower()
    if is_vercel_deployment:
        if not resource_environment:
            raise RuntimeError(
                "Vercel Preview and Production require DATAVISTA_RESOURCE_ENV."
            )
        if resource_environment != vercel_environment:
            raise RuntimeError(
                "DATAVISTA_RESOURCE_ENV must match VERCEL_ENV for the selected "
                "deployment."
            )
    elif resource_environment and resource_environment != environment:
        raise RuntimeError(
            "DATAVISTA_RESOURCE_ENV must match DATAVISTA_ENV outside Vercel."
        )

    secret_key = os.environ.get("SECRET_KEY")
    if is_secure_deployment and not _is_strong_production_secret(secret_key):
        deployment_name = "Production" if is_production else "Vercel Preview"
        raise RuntimeError(
            f"{deployment_name} requires a strong SECRET_KEY of at least 64 "
            "non-whitespace "
            "characters with sufficient character variety."
        )

    configured_database_url = os.environ.get("DATABASE_URL")
    if is_vercel_deployment and not configured_database_url:
        raise RuntimeError(
            "Vercel deployments require DATABASE_URL configured for PostgreSQL."
        )
    upload_request_limit = _upload_request_limit(is_vercel_deployment)

    proxy_hops = {name: _proxy_hop_count(name) for name in _PROXY_HOP_SETTINGS}
    app = Flask(
        __name__,
        instance_relative_config=True,
        template_folder="../templates",
        static_folder="../static",
    )
    app.config.from_mapping(
        DATAVISTA_ENV=environment,
        SECRET_KEY=secret_key or secrets.token_urlsafe(32),
        DATAVISTA_RESOURCE_ENV=resource_environment or None,
        SQLALCHEMY_DATABASE_URI=os.environ.get(
            "DATABASE_URL", "sqlite:///datavista.db"
        ),
        LLM_API_KEY=os.environ.get("LLM_API_KEY", ""),
        LLM_API_BASE_URL=os.environ.get(
            "LLM_API_BASE_URL", "https://api.openai.com/v1/chat/completions"
        ),
        LLM_MODEL=os.environ.get("LLM_MODEL", "gpt-4o-mini"),
        LLM_TIMEOUT_SECONDS=_environment_int("LLM_TIMEOUT_SECONDS", 8, 1, 120),
        SQLALCHEMY_TRACK_MODIFICATIONS=False,
        SEED_DEMO_DATA=_environment_bool("SEED_DEMO_DATA", default=False),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=True
        if is_secure_deployment
        else _environment_bool("SESSION_COOKIE_SECURE", default=False),
        PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
        WTF_CSRF_TIME_LIMIT=3600,
        MAX_CONTENT_LENGTH=upload_request_limit,
        UPLOAD_MAX_FILE_BYTES=upload_request_limit - _UPLOAD_MULTIPART_OVERHEAD,
        UPLOAD_MULTIPART_OVERHEAD_BYTES=_UPLOAD_MULTIPART_OVERHEAD,
        DATAVISTA_R2_ACCOUNT_ID=os.environ.get("DATAVISTA_R2_ACCOUNT_ID"),
        DATAVISTA_R2_BUCKET=os.environ.get("DATAVISTA_R2_BUCKET"),
        DATAVISTA_R2_ACCESS_KEY_ID=os.environ.get("DATAVISTA_R2_ACCESS_KEY_ID"),
        DATAVISTA_R2_SECRET_ACCESS_KEY=os.environ.get(
            "DATAVISTA_R2_SECRET_ACCESS_KEY"
        ),
        DATAVISTA_R2_UPLOAD_URL_TTL_SECONDS=os.environ.get(
            "DATAVISTA_R2_UPLOAD_URL_TTL_SECONDS", "300"
        ),
        DATAVISTA_R2_ENDPOINT_ORIGIN=None,
        TEMP_UPLOADS_REQUIRED=is_vercel_deployment,
        TEMP_UPLOAD_INITIATE_LIMIT=_environment_int(
            "TEMP_UPLOAD_INITIATE_LIMIT", 10, 1, 100_000
        ),
        TEMP_UPLOAD_RATE_WINDOW_SECONDS=_environment_int(
            "TEMP_UPLOAD_RATE_WINDOW_SECONDS", 600, 1, 604_800
        ),
        TEMP_UPLOAD_VALIDATE_LIMIT=_environment_int(
            "TEMP_UPLOAD_VALIDATE_LIMIT", 5, 1, 100
        ),
        AUTO_INIT_DB=False,
        DEBUG=_environment_bool("FLASK_DEBUG", default=False)
        and not is_secure_deployment,
        **proxy_hops,
        AUTH_LOGIN_ACCOUNT_IP_LIMIT=_environment_int(
            "AUTH_LOGIN_ACCOUNT_IP_LIMIT", 5, 1, 100_000
        ),
        AUTH_LOGIN_IP_LIMIT=_environment_int("AUTH_LOGIN_IP_LIMIT", 30, 1, 100_000),
        AUTH_LOGIN_WINDOW_SECONDS=_environment_int(
            "AUTH_LOGIN_WINDOW_SECONDS", 900, 1, 604_800
        ),
        AUTH_REGISTRATION_LIMIT=_environment_int(
            "AUTH_REGISTRATION_LIMIT", 5, 1, 100_000
        ),
        AUTH_REGISTRATION_WINDOW_SECONDS=_environment_int(
            "AUTH_REGISTRATION_WINDOW_SECONDS", 3600, 1, 604_800
        ),
        AUTH_INVITATION_CREATE_LIMIT=_environment_int(
            "AUTH_INVITATION_CREATE_LIMIT", 10, 1, 100_000
        ),
        AUTH_INVITATION_IP_LIMIT=_environment_int(
            "AUTH_INVITATION_IP_LIMIT", 30, 1, 100_000
        ),
        AUTH_INVITATION_ACCEPT_LIMIT=_environment_int(
            "AUTH_INVITATION_ACCEPT_LIMIT", 20, 1, 100_000
        ),
        AUTH_INVITATION_WINDOW_SECONDS=_environment_int(
            "AUTH_INVITATION_WINDOW_SECONDS", 3600, 1, 604_800
        ),
    )
    if test_config:
        app.config.update(test_config)
    app.config["DATAVISTA_R2_ENDPOINT_ORIGIN"] = None
    from .object_storage import R2Configuration

    r2_config_keys = (
        "DATAVISTA_R2_ACCOUNT_ID",
        "DATAVISTA_R2_BUCKET",
        "DATAVISTA_R2_ACCESS_KEY_ID",
        "DATAVISTA_R2_SECRET_ACCESS_KEY",
        "DATAVISTA_R2_UPLOAD_URL_TTL_SECONDS",
    )
    r2_configuration_requested = (
        is_vercel_deployment
        or any(
            app.config.get(key) not in (None, "")
            for key in r2_config_keys[:-1]
        )
        or r2_config_keys[-1] in os.environ
        or (
            test_config is not None
            and r2_config_keys[-1] in test_config
        )
    )
    if r2_configuration_requested:
        r2_configuration = R2Configuration.from_mapping(app.config)
        app.config["DATAVISTA_R2_ENDPOINT_ORIGIN"] = (
            r2_configuration.endpoint_origin
        )
    if is_vercel_deployment:
        _validate_vercel_upload_config(app, upload_request_limit)
    if is_secure_deployment:
        app.config.update(
            SECRET_KEY=secret_key,
            DATAVISTA_ENV=environment,
            DATAVISTA_RESOURCE_ENV=resource_environment or None,
            SEED_DEMO_DATA=False,
            SESSION_COOKIE_HTTPONLY=True,
            SESSION_COOKIE_SAMESITE="Lax",
            SESSION_COOKIE_SECURE=True,
            AUTO_INIT_DB=False,
            DEBUG=False,
        )

    database_uri = normalize_database_url(app.config["SQLALCHEMY_DATABASE_URI"])
    if (
        is_vercel_deployment
        and make_url(database_uri).drivername != "postgresql+psycopg"
    ):
        raise RuntimeError(
            "Vercel DATABASE_URL must use PostgreSQL with Psycopg 3."
        )
    app.config["SQLALCHEMY_DATABASE_URI"] = database_uri
    engine_options = dict(app.config.get("SQLALCHEMY_ENGINE_OPTIONS", {}))
    for key, value in engine_options_for_database(database_uri).items():
        engine_options.setdefault(key, value)
    app.config["SQLALCHEMY_ENGINE_OPTIONS"] = engine_options

    if any(app.config[name] for name in _PROXY_HOP_SETTINGS):
        app.wsgi_app = ProxyFix(
            app.wsgi_app,
            x_for=app.config["PROXY_FIX_X_FOR"],
            x_proto=app.config["PROXY_FIX_X_PROTO"],
            x_host=app.config["PROXY_FIX_X_HOST"],
            x_port=app.config["PROXY_FIX_X_PORT"],
        )

    if not is_vercel_deployment:
        os.makedirs(app.instance_path, exist_ok=True)
    db.init_app(app)
    csrf.init_app(app)

    from . import models  # noqa: F401
    from .tenancy import TenantIsolationError
    from .database import initialize_database
    from docs.routes import web

    app.register_blueprint(web)

    @app.errorhandler(CSRFError)
    def handle_csrf_error(error):
        message = "The form security token is invalid or expired. Please try again."
        if request.path.startswith("/api/"):
            return jsonify(error=message), 400
        return render_template("error.html", code=400, message=message), 400

    @app.errorhandler(HTTPException)
    def handle_http_error(error):
        status = error.code or 500
        if request.path.startswith("/api/"):
            if status == 413 and request.path in {
                "/api/datasets/import",
                "/api/datasets/preview",
            }:
                max_file_mib = app.config["UPLOAD_MAX_FILE_BYTES"] / (1024 * 1024)
                return (
                    jsonify(
                        error=(
                            "Upload request is too large. Choose a smaller file "
                            f"(maximum {max_file_mib:.2f} MiB)."
                        )
                    ),
                    status,
                )
            return jsonify(error=error.description), status
        return (
            render_template(
                "error.html",
                code=status,
                message=error.description,
            ),
            status,
        )

    @app.errorhandler(TenantIsolationError)
    def handle_tenant_isolation_error(error):
        db.session.rollback()
        if request.path.startswith("/api/"):
            return jsonify(error="Cross-company access is not permitted."), 403
        return (
            render_template(
                "error.html",
                code=403,
                message="Cross-company access is not permitted.",
            ),
            403,
        )

    @app.errorhandler(Exception)
    def handle_unexpected_error(error):
        trace_id = secrets.token_hex(16)
        app.logger.exception(
            "Unhandled DataVista error (trace_id=%s, route=%s)",
            trace_id,
            request.path,
        )
        if app.testing:
            raise error
        user = getattr(g, "current_user", None)
        if user is not None:
            from .models import ErrorEvent

            try:
                db.session.rollback()
                db.session.add(
                    ErrorEvent(
                        company_id=user.company_id,
                        actor_user_id=user.id,
                        trace_id=trace_id,
                        route=(request.endpoint or request.path)[:200],
                        error_type=type(error).__name__[:160],
                    )
                )
                db.session.commit()
            except Exception:
                db.session.rollback()
                app.logger.exception(
                    "Could not persist error event (trace_id=%s)", trace_id
                )
        else:
            db.session.rollback()
        if request.path.startswith("/api/"):
            return jsonify(error="Unexpected server error.", trace_id=trace_id), 500
        return (
            render_template(
                "error.html",
                code=500,
                message=f"An unexpected error occurred. Reference: {trace_id}",
            ),
            500,
        )

    @app.after_request
    def set_security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault(
            "Permissions-Policy",
            "camera=(), geolocation=(), microphone=()",
        )
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; base-uri 'self'; frame-ancestors 'none'; "
            "form-action 'self'; object-src 'none'; img-src 'self' data:; "
            "font-src 'self' https://fonts.gstatic.com data:; "
            "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
            "script-src 'self' https://unpkg.com https://cdn.jsdelivr.net "
            "https://cdnjs.cloudflare.com; connect-src 'self'"
            + (
                f" {app.config['DATAVISTA_R2_ENDPOINT_ORIGIN']}"
                if app.config["DATAVISTA_R2_ENDPOINT_ORIGIN"]
                else ""
            ),
        )
        return response

    with app.app_context():
        if db.engine.dialect.name == "sqlite":
            event.listen(
                db.engine,
                "connect",
                lambda connection, _: connection.execute("PRAGMA foreign_keys=ON"),
            )
        if app.config["AUTO_INIT_DB"]:
            initialize_database(seed_demo=app.config["SEED_DEMO_DATA"])

    return app
