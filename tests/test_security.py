"""Phase 6 security regression tests: API auth, /api/health hardening, CSRF, Socket.IO, prod config."""

from __future__ import annotations

import pytest

from config import Config
from tests.conftest import extract_csrf_token


def test_public_health_endpoint_hides_internal_details(client):
    resp = client.get("/api/health")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["ok"] is True
    assert data["status"] == "healthy"
    assert data["database_connected"] is True
    assert "ai_model_ready" in data
    assert "camera_connected" in data
    # Must NOT leak internal infrastructure details
    for sensitive_key in ("host", "port", "database", "collections", "tables", "dialect", "error", "model_path"):
        assert sensitive_key not in data


@pytest.mark.parametrize(
    "method,path",
    [
        ("GET", "/api/dashboard/stats"),
        ("GET", "/api/camera/status"),
        ("GET", "/api/camera/stream"),
        ("GET", "/api/vehicles"),
        ("GET", "/api/detections/history"),
        ("GET", "/api/traffic/density"),
        ("GET", "/api/traffic/history"),
        ("GET", "/api/signals/status"),
        ("GET", "/api/emergency/history"),
        ("GET", "/api/analytics"),
        ("GET", "/api/reports/export"),
        ("GET", "/api/settings"),
        ("POST", "/api/camera/start"),
        ("POST", "/api/camera/stop"),
        ("POST", "/api/camera/pause"),
        ("POST", "/api/camera/resume"),
        ("POST", "/api/camera/connect"),
        ("POST", "/api/video/upload"),
        ("POST", "/api/video/process"),
        ("POST", "/api/signals/optimize"),
        ("POST", "/api/signals/override"),
        ("POST", "/api/signals/auto"),
        ("POST", "/api/emergency/activate"),
        ("POST", "/api/emergency/clear"),
        ("POST", "/api/settings"),
    ],
)
def test_private_api_endpoints_require_auth_json_401(client, method, path):
    resp = client.open(path, method=method)
    assert resp.status_code == 401
    assert resp.is_json
    assert resp.get_json()["ok"] is False
    assert "auth" in resp.get_json()["error"].lower()


def test_csrf_required_on_auth_forms_and_private_api_posts(client, auth_client):
    # Unauthenticated login form POST without CSRF is blocked
    assert client.post("/login", data={"email": "a@b.com", "password": "Password123"}).status_code == 403
    assert client.post("/signup", data={"full_name": "A", "email": "a@b.com", "password": "Password123", "confirm_password": "Password123"}).status_code == 403

    # Authenticated POST without CSRF header is blocked with 403 JSON
    no_csrf = auth_client.post("/api/signals/auto", json={"enabled": False})
    assert no_csrf.status_code == 403
    assert no_csrf.is_json

    # Authenticated POST with bogus CSRF header is blocked with 403 JSON
    bad_csrf = auth_client.post("/api/signals/auto", json={"enabled": False}, headers={"X-CSRF-Token": "wrong-token"})
    assert bad_csrf.status_code == 403
    assert bad_csrf.is_json

    # Authenticated POST with valid CSRF header succeeds
    ok_csrf = auth_client.post("/api/signals/auto", json={"enabled": False}, headers=auth_client.csrf_headers)
    assert ok_csrf.status_code == 200
    assert ok_csrf.get_json()["ok"] is True


def test_csrf_rotates_on_login(client):
    su_tok = extract_csrf_token(client.get("/signup").get_data(as_text=True))
    client.post(
        "/signup",
        data={
            "csrf_token": su_tok,
            "full_name": "Rotate User",
            "email": "rotate@vadodara.local",
            "password": "RotatePassword#1",
            "confirm_password": "RotatePassword#1",
        },
    )
    pre_login_tok = extract_csrf_token(client.get("/login").get_data(as_text=True))
    client.post(
        "/login",
        data={
            "csrf_token": pre_login_tok,
            "email": "rotate@vadodara.local",
            "password": "RotatePassword#1",
        },
    )
    post_login_tok = extract_csrf_token(client.get("/").get_data(as_text=True))
    assert post_login_tok != pre_login_tok


def test_socketio_rejects_unauthenticated_and_allows_authenticated(test_app, client, auth_client):
    app, socketio = test_app

    # Unauthenticated Socket.IO client must be rejected
    unauth_sio = socketio.test_client(app, flask_test_client=client)
    assert not unauth_sio.is_connected()

    # Authenticated Socket.IO client connects and receives initial snapshots
    auth_sio = socketio.test_client(app, flask_test_client=auth_client)
    assert auth_sio.is_connected()
    received = auth_sio.get_received()
    event_names = {ev["name"] for ev in received}
    assert {"camera_status", "traffic_update", "signal_update"}.issubset(event_names)

    # Trigger a broadcast while connected; only authenticated room receives it
    app.extensions["traffic_services"]["signals"].set_auto_cycle(False)
    after = auth_sio.get_received()
    assert any(ev["name"] == "signal_update" for ev in after)
    assert not unauth_sio.is_connected()
    with pytest.raises(RuntimeError, match="not connected"):
        unauth_sio.get_received()

    auth_sio.disconnect()


def test_production_config_validation_blocks_insecure_defaults():
    # Missing/placeholder/short SECRET_KEY rejected in production
    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        Config.validate_for_env(
            env="production",
            secret_key="",
            cors_origins=["https://traffic.example.com"],
            session_cookie_secure=True,
            csrf_enabled=True,
        )

    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        Config.validate_for_env(
            env="production",
            secret_key="replace-with-a-random-secret-key",
            cors_origins=["https://traffic.example.com"],
            session_cookie_secure=True,
            csrf_enabled=True,
        )

    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        Config.validate_for_env(
            env="production",
            secret_key="too-short",
            cors_origins=["https://traffic.example.com"],
            session_cookie_secure=True,
            csrf_enabled=True,
        )

    # Wildcard CORS rejected in production
    with pytest.raises(RuntimeError, match="CORS_ALLOWED_ORIGINS"):
        Config.validate_for_env(
            env="production",
            secret_key="a" * 48,
            cors_origins=["*"],
            session_cookie_secure=True,
            csrf_enabled=True,
        )

    # Valid strong SECRET_KEY + explicit origin passes
    Config.validate_for_env(
        env="production",
        secret_key="a" * 48,
        cors_origins=["https://traffic.example.com"],
        session_cookie_secure=True,
        csrf_enabled=True,
    )

    with pytest.raises(RuntimeError, match="SESSION_COOKIE_SECURE"):
        Config.validate_for_env(
            env="production",
            secret_key="a" * 48,
            cors_origins=["https://traffic.example.com"],
            session_cookie_secure=False,
            csrf_enabled=True,
        )

    with pytest.raises(RuntimeError, match="CSRF_ENABLED"):
        Config.validate_for_env(
            env="production",
            secret_key="a" * 48,
            cors_origins=["https://traffic.example.com"],
            session_cookie_secure=True,
            csrf_enabled=False,
        )

    Config.validate_for_env(
        env="production",
        secret_key="a" * 48,
        cors_origins=["https://traffic.example.com"],
        session_cookie_secure=True,
        csrf_enabled=True,
    )

    # Development remains configurable with the existing local settings.
    Config.validate_for_env(
        env="development",
        session_cookie_secure=False,
        csrf_enabled=False,
    )
    assert Config.HOST == "127.0.0.1"

    # Local dev port stays 5005
    assert Config.PORT == 5005
