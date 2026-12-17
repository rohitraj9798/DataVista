from app import app


def test_health():
    c = app.test_client()
    response = c.get("/health")
    assert response.status_code == 200
    assert response.get_json() == {"status": "ok"}


def test_marketing_and_auth_pages_render():
    c = app.test_client()
    assert c.get("/").status_code == 200
    assert c.get("/login").status_code == 200
    assert c.get("/register").status_code == 200


def test_protected_dashboard_and_api_require_authentication():
    c = app.test_client()
    assert c.get("/dashboard").status_code == 302
    response = c.get("/api/overview")
    assert response.status_code == 401
    assert response.get_json()["error"] == "Authentication required."
    assert c.get("/api/ml/forecast?dataset_id=1").status_code == 401


def test_security_headers_are_set_on_html_and_api_responses():
    c = app.test_client()
    for response in (c.get("/login"), c.get("/health")):
        assert response.headers["X-Content-Type-Options"] == "nosniff"
        assert response.headers["X-Frame-Options"] == "DENY"
        assert response.headers["Referrer-Policy"] == "strict-origin-when-cross-origin"
        assert "frame-ancestors 'none'" in response.headers["Content-Security-Policy"]
