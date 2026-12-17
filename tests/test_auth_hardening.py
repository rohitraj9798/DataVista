import re
from datetime import datetime, timedelta, timezone

import pytest
from werkzeug.security import generate_password_hash

import datavista.rate_limiting as rate_limiting
from datavista import create_app
from datavista.extensions import db
from datavista.models import AuthRateLimit, Company, CompanyInvite, User


@pytest.fixture
def app(monkeypatch, tmp_path):
    monkeypatch.setenv("DATAVISTA_ENV", "test")
    return create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "auth-hardening-tests-only-secret",
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 'auth.db'}",
            "AUTO_INIT_DB": True,
            "SEED_DEMO_DATA": False,
            "WTF_CSRF_ENABLED": True,
            "AUTH_LOGIN_ACCOUNT_IP_LIMIT": 2,
            "AUTH_LOGIN_IP_LIMIT": 20,
            "AUTH_LOGIN_WINDOW_SECONDS": 60,
            "AUTH_REGISTRATION_LIMIT": 2,
            "AUTH_REGISTRATION_WINDOW_SECONDS": 60,
            "AUTH_INVITATION_CREATE_LIMIT": 1,
            "AUTH_INVITATION_IP_LIMIT": 20,
            "AUTH_INVITATION_ACCEPT_LIMIT": 1,
            "AUTH_INVITATION_WINDOW_SECONDS": 60,
        }
    )


def _csrf(client, path="/login"):
    response = client.get(path)
    assert response.status_code == 200
    match = re.search(rb'<meta name="csrf-token" content="([^"]+)"', response.data)
    assert match is not None
    return match.group(1).decode()


def _create_user(app, email, role="business_owner", company_name=None):
    with app.app_context():
        if company_name:
            company = Company(
                name=company_name,
                slug=company_name.lower().replace(" ", "-"),
            )
            db.session.add(company)
            db.session.flush()
        else:
            company = Company.query.filter_by(slug="test-workspace").one()
        user = User(
            name=email.split("@")[0],
            email=email,
            password_hash=generate_password_hash("ValidPassword123!"),
            role=role,
            company_id=company.id,
        )
        db.session.add(user)
        db.session.commit()
        return user.id, company.id


def _authenticated_client(app, user_id, company_id):
    client = app.test_client()
    with client.session_transaction() as browser_session:
        browser_session["uid"] = user_id
        browser_session["company_id"] = company_id
    return client


def _create_invite(client, email, role="viewer"):
    token = _csrf(client, "/dashboard")
    return client.post(
        "/api/company/invites",
        json={"email": email, "role": role},
        headers={"X-CSRFToken": token},
    )


def _accept_invite(client, token, email):
    csrf_token = _csrf(client)
    return client.post(
        "/api/company/invites/accept",
        json={
            "token": token,
            "name": "Invited User",
            "email": email,
            "password": "ValidPassword123!",
        },
        headers={"X-CSRFToken": csrf_token},
    )


def test_repeated_failed_logins_are_throttled_with_non_enumerating_responses(app):
    _create_user(app, "known@example.test")
    client = app.test_client()
    csrf_token = _csrf(client)

    existing_user_failure = client.post(
        "/login",
        data={
            "csrf_token": csrf_token,
            "email": "known@example.test",
            "password": "wrong",
        },
    )
    unknown_user_failure = client.post(
        "/login",
        data={
            "csrf_token": csrf_token,
            "email": "unknown@example.test",
            "password": "wrong",
        },
    )
    assert existing_user_failure.status_code == 200
    assert unknown_user_failure.status_code == 200
    assert b"Email or password is incorrect." in existing_user_failure.data
    assert b"Email or password is incorrect." in unknown_user_failure.data

    second_known_failure = client.post(
        "/login",
        data={
            "csrf_token": csrf_token,
            "email": "known@example.test",
            "password": "wrong",
        },
    )
    assert second_known_failure.status_code == 200
    repeated = client.post(
        "/login",
        data={
            "csrf_token": csrf_token,
            "email": "known@example.test",
            "password": "wrong",
        },
    )
    assert repeated.status_code == 429
    assert repeated.headers["Retry-After"] == "60"
    assert b"Too many sign-in attempts" in repeated.data


def test_login_rate_limit_recovers_after_configured_window(app, monkeypatch):
    now = datetime(2026, 1, 1, 12, 0, 0)
    monkeypatch.setattr(rate_limiting, "_utcnow", lambda: now)
    client = app.test_client()
    csrf_token = _csrf(client)
    payload = {
        "csrf_token": csrf_token,
        "email": "recovery@example.test",
        "password": "wrong",
    }

    assert client.post("/login", data=payload).status_code == 200
    assert client.post("/login", data=payload).status_code == 200
    blocked = client.post("/login", data=payload)
    assert blocked.status_code == 429

    now += timedelta(seconds=61)
    recovered = client.post("/login", data=payload)
    assert recovered.status_code == 200
    assert b"Email or password is incorrect." in recovered.data


def test_registration_is_throttled_after_configured_attempts(app):
    client = app.test_client()
    csrf_token = _csrf(client, "/register")

    for index in range(2):
        response = client.post(
            "/register",
            data={
                "csrf_token": csrf_token,
                "name": f"Registrant {index}",
                "company_name": f"Registrant Company {index}",
                "email": f"registrant-{index}@example.test",
                "password": "ValidPassword123!",
            },
        )
        assert response.status_code == 302

    throttled = client.post(
        "/register",
        data={
            "csrf_token": csrf_token,
            "name": "Third Registrant",
            "company_name": "Third Company",
            "email": "registrant-3@example.test",
            "password": "ValidPassword123!",
        },
    )
    assert throttled.status_code == 429
    assert throttled.headers["Retry-After"] == "60"
    with app.app_context():
        assert User.query.filter(User.email.like("registrant-%@example.test")).count() == 2


def test_invitation_creation_is_rate_limited_and_csrf_remains_required(app):
    admin_id, company_id = _create_user(app, "invite-admin@example.test", "admin")
    client = _authenticated_client(app, admin_id, company_id)

    missing_csrf = client.post(
        "/api/company/invites",
        json={"email": "new-member@example.test", "role": "viewer"},
    )
    assert missing_csrf.status_code == 400

    first = _create_invite(client, "first-member@example.test")
    assert first.status_code == 201
    second = _create_invite(client, "second-member@example.test")
    assert second.status_code == 429
    assert second.headers["Retry-After"] == "60"
    with app.app_context():
        assert CompanyInvite.query.count() == 1


def test_invitation_acceptance_is_rate_limited_and_csrf_remains_required(app):
    client = app.test_client()
    csrf_token = _csrf(client)
    payload = {
        "token": "invalid-invitation-token-123456",
        "name": "Invitee",
        "email": "invitee@example.test",
        "password": "ValidPassword123!",
    }

    missing_csrf = client.post("/api/company/invites/accept", json=payload)
    assert missing_csrf.status_code == 400

    first = client.post(
        "/api/company/invites/accept",
        json=payload,
        headers={"X-CSRFToken": csrf_token},
    )
    assert first.status_code == 400
    second = client.post(
        "/api/company/invites/accept",
        json=payload,
        headers={"X-CSRFToken": csrf_token},
    )
    assert second.status_code == 429
    assert second.headers["Retry-After"] == "60"


def test_expired_and_reused_invitation_tokens_are_rejected(app):
    app.config["AUTH_INVITATION_CREATE_LIMIT"] = 10
    app.config["AUTH_INVITATION_ACCEPT_LIMIT"] = 10
    admin_id, company_id = _create_user(app, "invite-owner@example.test", "admin")
    admin = _authenticated_client(app, admin_id, company_id)
    expired = _create_invite(admin, "expired-member@example.test")
    assert expired.status_code == 201
    expired_token = expired.get_json()["invite_token"]

    with app.app_context():
        invitation = CompanyInvite.query.filter_by(
            email="expired-member@example.test"
        ).one()
        invitation.expires_at = (
            datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(seconds=1)
        )
        db.session.commit()

    invitee = app.test_client()
    assert (
        _accept_invite(invitee, expired_token, "expired-member@example.test").status_code
        == 400
    )

    valid = _create_invite(admin, "single-use-member@example.test")
    assert valid.status_code == 201
    valid_token = valid.get_json()["invite_token"]
    invitee = app.test_client()
    accepted = _accept_invite(invitee, valid_token, "single-use-member@example.test")
    assert accepted.status_code == 201
    reused = _accept_invite(invitee, valid_token, "single-use-member@example.test")
    assert reused.status_code == 400


def test_cross_tenant_session_and_invitation_attempts_are_rejected(app):
    app.config["AUTH_INVITATION_CREATE_LIMIT"] = 10
    company_a_user, company_a = _create_user(
        app, "tenant-a@example.test", "admin", company_name="Tenant A"
    )
    company_b_user, company_b = _create_user(
        app, "tenant-b@example.test", "admin", company_name="Tenant B"
    )

    tampered_client = _authenticated_client(app, company_a_user, company_b)
    assert tampered_client.get("/api/me").status_code == 401

    admin_a = _authenticated_client(app, company_a_user, company_a)
    cross_tenant_invite = _create_invite(admin_a, "tenant-b@example.test")
    assert cross_tenant_invite.status_code == 409

    invitation = _create_invite(admin_a, "intended-member@example.test")
    assert invitation.status_code == 201
    token = invitation.get_json()["invite_token"]
    invitee = app.test_client()
    mismatched_email = _accept_invite(invitee, token, "tenant-b@example.test")
    assert mismatched_email.status_code == 400

    with app.app_context():
        assert User.query.filter_by(email="tenant-b@example.test").one().company_id == company_b
        assert CompanyInvite.query.filter_by(
            email="tenant-b@example.test"
        ).count() == 0
        assert CompanyInvite.query.filter_by(
            email="intended-member@example.test"
        ).one().company_id == company_a
        assert AuthRateLimit.query.count() > 0
