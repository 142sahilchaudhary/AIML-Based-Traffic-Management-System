"""Tests for Login, Signup, User Roles, Forgot Password, Logout, and MongoDB compatibility."""

from __future__ import annotations

from database import get_collection, get_db_status
from database.models import TRAFFIC_SIGNALS, USERS
from tests.conftest import extract_csrf_token


def _csrf_from(client, path: str) -> str:
    resp = client.get(path)
    assert resp.status_code == 200
    return extract_csrf_token(resp.get_data(as_text=True))


def test_dashboard_requires_login(client):
    resp = client.get("/", follow_redirects=False)
    assert resp.status_code == 302
    assert "/login" in resp.headers["Location"]


def test_login_signup_forgot_pages_render(client):
    assert client.get("/login").status_code == 200
    assert client.get("/signup").status_code == 200
    assert client.get("/forgot-password").status_code == 200


def test_signup_hashes_password_sets_role_and_rejects_duplicate(client):
    raw_password = "SecurePassword#2026"
    tok = _csrf_from(client, "/signup")
    r1 = client.post(
        "/signup",
        data={
            "csrf_token": tok,
            "full_name": "Sahil Chaudhary",
            "email": "sahil@vadodara.local",
            "password": raw_password,
            "confirm_password": raw_password,
        },
        follow_redirects=False,
    )
    assert r1.status_code == 302
    assert "/login" in r1.headers["Location"]

    user_doc = get_collection(USERS).find_one({"email": "sahil@vadodara.local"})
    assert user_doc is not None
    assert user_doc["full_name"] == "Sahil Chaudhary"
    assert user_doc["role"] == "operator"
    assert user_doc["password_hash"] != raw_password
    assert len(user_doc["password_hash"]) > 30

    tok2 = _csrf_from(client, "/signup")
    r2 = client.post(
        "/signup",
        data={
            "csrf_token": tok2,
            "full_name": "Duplicate User",
            "email": "SAHIL@vadodara.local",
            "password": raw_password,
            "confirm_password": raw_password,
        },
    )
    assert r2.status_code == 409
    assert "already exists" in r2.get_data(as_text=True).lower()


def test_signup_validation_errors(client):
    tok = _csrf_from(client, "/signup")
    r1 = client.post(
        "/signup",
        data={
            "csrf_token": tok,
            "full_name": "Test User",
            "email": "mismatch@example.com",
            "password": "Password123",
            "confirm_password": "Password456",
        },
    )
    assert r1.status_code == 400
    assert "do not match" in r1.get_data(as_text=True).lower()

    r2 = client.post(
        "/signup",
        data={
            "csrf_token": tok,
            "full_name": "Test User",
            "email": "short@example.com",
            "password": "123",
            "confirm_password": "123",
        },
    )
    assert r2.status_code == 400

    r3 = client.post(
        "/signup",
        data={
            "csrf_token": tok,
            "full_name": "Test User",
            "email": "not-an-email",
            "password": "Password123",
            "confirm_password": "Password123",
        },
    )
    assert r3.status_code == 400


def test_valid_login_invalid_login_and_logout(client):
    su_tok = _csrf_from(client, "/signup")
    client.post(
        "/signup",
        data={
            "csrf_token": su_tok,
            "full_name": "Traffic Operator",
            "email": "operator@vadodara.local",
            "password": "OperatorPassword1",
            "confirm_password": "OperatorPassword1",
        },
    )

    li_tok = _csrf_from(client, "/login")
    bad = client.post(
        "/login",
        data={"csrf_token": li_tok, "email": "operator@vadodara.local", "password": "WrongPassword"},
        follow_redirects=False,
    )
    assert bad.status_code == 401
    assert "invalid email or password" in bad.get_data(as_text=True).lower()

    unknown = client.post(
        "/login",
        data={"csrf_token": li_tok, "email": "nobody@vadodara.local", "password": "OperatorPassword1"},
        follow_redirects=False,
    )
    assert unknown.status_code == 401

    good = client.post(
        "/login",
        data={
            "csrf_token": li_tok,
            "email": "operator@vadodara.local",
            "password": "OperatorPassword1",
            "remember": "1",
        },
        follow_redirects=False,
    )
    assert good.status_code == 302
    assert good.headers["Location"].endswith("/")

    dash = client.get("/")
    assert dash.status_code == 200
    html = dash.get_data(as_text=True)
    assert "Traffic Operator" in html
    assert "Logout" in html
    assert "Command Overview" in html
    assert "MongoDB" in html

    # GET /logout is no longer allowed (CSRF-safe POST only)
    assert client.get("/logout").status_code == 405

    # POST /logout without CSRF is rejected
    assert client.post("/logout").status_code == 403

    # POST /logout with valid rotated CSRF token succeeds
    dash_tok = extract_csrf_token(html)
    out = client.post("/logout", data={"csrf_token": dash_tok}, follow_redirects=False)
    assert out.status_code == 302
    assert "/login" in out.headers["Location"]

    after_logout = client.get("/", follow_redirects=False)
    assert after_logout.status_code == 302
    assert "/login" in after_logout.headers["Location"]


def test_forgot_password_submission(client):
    tok = _csrf_from(client, "/forgot-password")
    bad = client.post("/forgot-password", data={"csrf_token": tok, "email": "invalid"})
    assert bad.status_code == 400

    good = client.post("/forgot-password", data={"csrf_token": tok, "email": "operator@vadodara.local"})
    assert good.status_code == 200
    assert "not configured on this local server" in good.get_data(as_text=True).lower()


def test_existing_collections_and_apis_remain_intact(auth_client):
    status = get_db_status()
    assert status["connected"] is True
    assert status["dialect"] == "mongodb"
    expected_collections = {
        "users",
        "camera_sources",
        "detection_sessions",
        "vehicles",
        "traffic_records",
        "traffic_density",
        "traffic_signals",
        "signal_history",
        "emergency_alerts",
        "system_settings",
    }
    assert expected_collections.issubset(set(status["collections"]))
    assert expected_collections.issubset(set(status["tables"]))

    assert get_collection(TRAFFIC_SIGNALS).count_documents({}) == 4

    assert auth_client.get("/api/health").status_code == 200
    assert auth_client.get("/api/dashboard/stats").status_code == 200
    assert auth_client.get("/api/signals/status").status_code == 200
    assert auth_client.get("/api/traffic/density").status_code == 200
    assert auth_client.get("/api/analytics").status_code == 200
    assert auth_client.get("/api/camera/status").status_code == 200
