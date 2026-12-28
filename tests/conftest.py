"""Shared pytest fixtures using an isolated temporary MongoDB database.

Tests run against real PyMongo + MongoDB using a unique database name
(`traffic_management_system_pytest_<id>`) that is dropped on teardown so the
production `traffic_management_system` database is never modified.
"""

from __future__ import annotations

import re
import sys
import uuid
from pathlib import Path

import pytest

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app import create_app
from config import Config
from database import close_db, get_client

CSRF_INPUT_RE = re.compile(r'name="csrf_token"\s+value="([^"]+)"')
CSRF_META_RE = re.compile(r'<meta\s+name="csrf-token"\s+content="([^"]+)"')


def extract_csrf_token(html: str) -> str:
    m = CSRF_INPUT_RE.search(html) or CSRF_META_RE.search(html)
    assert m is not None, "Expected CSRF token in HTML response."
    return m.group(1)


@pytest.fixture()
def test_app():
    test_db_name = f"traffic_management_system_pytest_{uuid.uuid4().hex[:8]}"
    app, socketio = create_app(
        mongodb_uri=Config.MONGODB_URI,
        mongodb_database=test_db_name,
        load_yolo_on_start=False,
        start_signal_ticker=False,
    )
    app.config["TESTING"] = True
    yield app, socketio

    client = get_client()
    if client is not None:
        try:
            client.drop_database(test_db_name)
        except Exception:
            pass
    app.extensions["shutdown_resources"]()
    close_db()


@pytest.fixture()
def client(test_app):
    app, _ = test_app
    with app.test_client() as c:
        yield c


@pytest.fixture()
def auth_client(test_app):
    """Authenticated test client with real session cookie & CSRF token."""
    app, _ = test_app
    c = app.test_client()

    # Sign up using real CSRF token
    su_page = c.get("/signup")
    tok = extract_csrf_token(su_page.get_data(as_text=True))
    c.post(
        "/signup",
        data={
            "csrf_token": tok,
            "full_name": "Pytest Operator",
            "email": "pytest@vadodara.local",
            "password": "PytestPassword#123",
            "confirm_password": "PytestPassword#123",
        },
        follow_redirects=False,
    )

    # Log in using real CSRF token
    li_page = c.get("/login")
    tok = extract_csrf_token(li_page.get_data(as_text=True))
    resp = c.post(
        "/login",
        data={
            "csrf_token": tok,
            "email": "pytest@vadodara.local",
            "password": "PytestPassword#123",
        },
        follow_redirects=False,
    )
    assert resp.status_code == 302

    # Read rotated CSRF token from dashboard meta tag
    dash = c.get("/")
    assert dash.status_code == 200
    c.csrf_token = extract_csrf_token(dash.get_data(as_text=True))  # type: ignore[attr-defined]
    c.csrf_headers = {"X-CSRF-Token": c.csrf_token}  # type: ignore[attr-defined]
    yield c
