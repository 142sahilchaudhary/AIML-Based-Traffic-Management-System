"""Production WSGI entry point for Gunicorn."""

from __future__ import annotations

import atexit

from app import create_app

# Gunicorn imports this module once in each worker process. Keep this at module
# scope so application services are initialized once for that process.
app, socketio = create_app()
atexit.register(app.extensions["shutdown_resources"])
