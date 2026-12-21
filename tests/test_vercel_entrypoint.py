import importlib
from pathlib import Path

import pytest


def test_root_app_exports_flask_instance():
    import app as application_module

    assert application_module.app.name == "datavista"
    assert application_module.app.config["AUTO_INIT_DB"] is False
    assert application_module.app.config["SEED_DEMO_DATA"] is False


def test_root_app_is_not_initialized_twice(monkeypatch):
    import datavista

    original_create_app = datavista.create_app
    calls = []

    def counted_create_app(*args, **kwargs):
        calls.append((args, kwargs))
        return original_create_app(*args, **kwargs)

    monkeypatch.setattr(datavista, "create_app", counted_create_app)

    application_module = importlib.import_module("app")
    importlib.reload(application_module)

    assert len(calls) == 1
    assert application_module.app.name == "datavista"


def test_root_app_serves_marketing_and_static_routes(monkeypatch):
    monkeypatch.delenv("VERCEL_ENV", raising=False)
    monkeypatch.delenv("DATAVISTA_ENV", raising=False)
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")

    import app as application_module

    client = application_module.app.test_client()
    assert client.get("/").status_code == 200
    assert client.get("/static/favicon.svg").status_code == 200


@pytest.mark.parametrize("vercel_environment", ("preview", "production"))
def test_vercel_security_guards_remain_intact(monkeypatch, vercel_environment):
    from datavista import create_app

    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    monkeypatch.setenv("VERCEL_ENV", vercel_environment)
    monkeypatch.setenv("DATAVISTA_ENV", vercel_environment)
    monkeypatch.setenv("DATAVISTA_RESOURCE_ENV", vercel_environment)
    monkeypatch.setenv(
        "DATABASE_URL",
        f"postgresql+psycopg://synthetic:synthetic@127.0.0.1:5432/datavista_{vercel_environment}",
    )
    monkeypatch.setenv(
        "SECRET_KEY",
        "local-preview-only-secret-value-0123456789-ABCDEFGHIJKLMNOPQRSTUVWXYZ",
    )
    monkeypatch.setenv("SEED_DEMO_DATA", "true")
    monkeypatch.setenv("FLASK_DEBUG", "true")
    monkeypatch.setenv("DATAVISTA_R2_ACCOUNT_ID", "0" * 32)
    monkeypatch.setenv("DATAVISTA_R2_BUCKET", "local-preview-test")
    monkeypatch.setenv("DATAVISTA_R2_ACCESS_KEY_ID", "test-access-key")
    monkeypatch.setenv("DATAVISTA_R2_SECRET_ACCESS_KEY", "test-secret-key")

    configured_app = create_app()

    assert configured_app.config["AUTO_INIT_DB"] is False
    assert configured_app.config["SEED_DEMO_DATA"] is False
    assert configured_app.config["SESSION_COOKIE_SECURE"] is True
    assert configured_app.config["SESSION_COOKIE_HTTPONLY"] is True
    assert configured_app.config["SESSION_COOKIE_SAMESITE"] == "Lax"
    assert configured_app.config["DEBUG"] is False


def test_python_version_pin_is_exact():
    repository = Path(__file__).resolve().parents[1]
    assert (repository / ".python-version").read_text(encoding="utf-8") == "3.13\n"
