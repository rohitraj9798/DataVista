import re

import pytest
from werkzeug.security import check_password_hash, generate_password_hash

from datavista import create_app
from datavista.extensions import db
from datavista.models import User


@pytest.fixture
def app():
    return create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "phase-three-test-secret",
            "SQLALCHEMY_DATABASE_URI": "sqlite://",
            "AUTO_INIT_DB": True,
            "SEED_DEMO_DATA": False,
            "WTF_CSRF_ENABLED": True,
        }
    )


def csrf_token(client, path):
    response = client.get(path)
    assert response.status_code == 200
    match = re.search(rb'name="csrf_token"[^>]*value="([^"]+)"', response.data)
    assert match is not None
    return match.group(1).decode()


def add_user(app, email, role):
    with app.app_context():
        user = User(
            name=role.title(),
            email=email,
            password_hash=generate_password_hash("TestPassword123!", method="scrypt"),
            role=role,
        )
        db.session.add(user)
        db.session.commit()
        return user.id


def assume_user(client, user_id):
    with client.session_transaction() as user_session:
        user_session["uid"] = user_id


def test_registration_hashes_password_and_does_not_accept_client_role(app):
    client = app.test_client()
    token = csrf_token(client, "/register")

    rejected = client.post(
        "/register",
        data={"name": "New User", "email": "new@example.com", "password": "Password123"},
    )
    assert rejected.status_code == 400
    assert b"form security token" in rejected.data

    response = client.post(
        "/register",
        data={
            "csrf_token": token,
            "name": "New User",
            "company_name": "Acme Store",
            "email": " NEW@example.com ",
            "password": "Password123",
            "role": "admin",
        },
    )
    assert response.status_code == 302
    with app.app_context():
        user = User.query.filter_by(email="new@example.com").one()
        assert user.role == "business_owner"
        assert user.company.name == "Acme Store"
        assert user.password_hash != "Password123"
        assert check_password_hash(user.password_hash, "Password123")
        assert user.password_hash.startswith("scrypt:")


def test_registration_validates_fields_and_duplicate_email(app):
    client = app.test_client()
    token = csrf_token(client, "/register")
    response = client.post(
        "/register",
        data={
            "csrf_token": token,
            "name": " ",
            "company_name": "Example Store",
            "email": "not-an-email",
            "password": "short",
        },
    )
    assert response.status_code == 200
    assert b"Enter a name, a valid email" in response.data

    token = csrf_token(client, "/register")
    valid = {
        "csrf_token": token,
        "name": "New User",
        "company_name": "Duplicate Store",
        "email": "duplicate@example.com",
        "password": "Password123",
    }
    assert client.post("/register", data=valid).status_code == 302
    token = csrf_token(client, "/register")
    valid["csrf_token"] = token
    duplicate = client.post("/register", data=valid)
    assert duplicate.status_code == 200
    assert b"Unable to create an account" in duplicate.data


def test_login_session_and_csrf_protected_logout(app):
    client = app.test_client()
    token = csrf_token(client, "/register")
    client.post(
        "/register",
        data={
            "csrf_token": token,
            "name": "Member",
            "company_name": "Member Store",
            "email": "member@example.com",
            "password": "Password123",
        },
    )

    token = csrf_token(client, "/login")
    bad_login = client.post(
        "/login",
        data={"csrf_token": token, "email": "member@example.com", "password": "incorrect"},
    )
    assert bad_login.status_code == 200
    assert b"Email or password is incorrect" in bad_login.data

    token = csrf_token(client, "/login")
    login_response = client.post(
        "/login",
        data={"csrf_token": token, "email": "member@example.com", "password": "Password123"},
    )
    assert login_response.status_code == 302
    cookie = login_response.headers["Set-Cookie"]
    assert "HttpOnly" in cookie
    assert "SameSite=Lax" in cookie
    assert client.get("/dashboard").status_code == 200
    assert client.get("/api/me").get_json()["user"]["role"] == "business_owner"

    dashboard = client.get("/dashboard")
    token_match = re.search(rb'name="csrf_token"[^>]*value="([^"]+)"', dashboard.data)
    assert token_match is not None
    assert client.get("/logout").status_code == 405
    assert client.post("/logout").status_code == 400
    logout_response = client.post(
        "/logout",
        data={"csrf_token": token_match.group(1).decode()},
    )
    assert logout_response.status_code == 302
    assert client.get("/dashboard").status_code == 302
    assert client.get("/api/me").status_code == 401


def test_roles_restrict_admin_api_and_admin_can_change_roles(app):
    manager_id = add_user(app, "manager@example.com", "business_owner")
    analyst_id = add_user(app, "analyst@example.com", "data_analyst")
    admin_id = add_user(app, "admin@example.com", "admin")

    manager = app.test_client()
    assume_user(manager, manager_id)
    assert manager.get("/dashboard").status_code == 200
    assert manager.get("/api/admin/users").status_code == 403

    analyst = app.test_client()
    assume_user(analyst, analyst_id)
    assert analyst.get("/api/overview").status_code == 200
    assert analyst.get("/api/overview").get_json() == {"empty": True}
    dashboard = analyst.get("/dashboard")
    assert dashboard.status_code == 200
    assert b'aria-label="Search is coming soon"' in dashboard.data
    assert b'title="Search is coming soon" disabled' in dashboard.data
    assert analyst.get("/api/admin/users").status_code == 403

    admin = app.test_client()
    assume_user(admin, admin_id)
    users_response = admin.get("/api/admin/users")
    assert users_response.status_code == 200
    users = users_response.get_json()["users"]
    assert len(users) == 3
    assert all("password_hash" not in user for user in users)

    csrf_match = re.search(
        rb'name="csrf_token"[^>]*value="([^"]+)"',
        admin.get("/dashboard").data,
    )
    assert csrf_match is not None
    csrf_header = {"X-CSRFToken": csrf_match.group(1).decode()}
    updated = admin.patch(
        f"/api/admin/users/{analyst_id}/role",
        json={"role": "business_owner"},
        headers=csrf_header,
    )
    assert updated.status_code == 200
    assert updated.get_json()["user"]["role"] == "business_owner"

    invalid_role = admin.patch(
        f"/api/admin/users/{manager_id}/role",
        json={"role": "owner"},
        headers=csrf_header,
    )
    assert invalid_role.status_code == 400
    self_demotion = admin.patch(
        f"/api/admin/users/{admin_id}/role",
        json={"role": "data_analyst"},
        headers=csrf_header,
    )
    assert self_demotion.status_code == 409
