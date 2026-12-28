"""Shared pytest fixtures using an isolated temporary MongoDB database.

Tests run against real PyMongo + MongoDB using a unique database name
(`traffic_management_system_pytest_<id>`) that is dropped on teardown so the
production `traffic_management_system` database is never modified.
"""

from __future__ import annotations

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
