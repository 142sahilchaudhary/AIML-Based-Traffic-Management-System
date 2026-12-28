"""Tests for the production WSGI entry point without starting app services."""

from __future__ import annotations

import atexit
import importlib.util
from pathlib import Path
from types import SimpleNamespace

import app as app_module


def test_wsgi_entry_point_initializes_once_and_registers_cleanup(monkeypatch):
    cleanup = lambda: None
    flask_app = SimpleNamespace(extensions={"shutdown_resources": cleanup})
    socketio = object()
    factory_calls = []
    cleanup_registrations = []

    def fake_create_app():
        factory_calls.append(True)
        return flask_app, socketio

    monkeypatch.setattr(app_module, "create_app", fake_create_app)
    monkeypatch.setattr(atexit, "register", lambda callback: cleanup_registrations.append(callback))

    entry_path = Path(__file__).resolve().parents[1] / "wsgi.py"
    spec = importlib.util.spec_from_file_location("test_wsgi_entry_point", entry_path)
    assert spec is not None and spec.loader is not None
    wsgi_module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(wsgi_module)

    assert factory_calls == [True]
    assert wsgi_module.app is flask_app
    assert wsgi_module.socketio is socketio
    assert cleanup_registrations == [cleanup]
