"""Session-based authentication & CSRF security helpers (zero external deps).

Uses Python standard library `secrets` and `hmac.compare_digest` with Flask's
signed session cookie for constant-time CSRF validation.
"""

from __future__ import annotations

import hmac
import secrets
from typing import Any

from flask import jsonify, request, session, url_for

CSRF_SESSION_KEY = "_csrf_token"
CSRF_HEADER_NAME = "X-CSRF-Token"
CSRF_FORM_FIELD = "csrf_token"
UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def get_csrf_token() -> str:
    """Return the current session's CSRF token, creating one if absent."""
    token = session.get(CSRF_SESSION_KEY)
    if not token or not isinstance(token, str):
        token = secrets.token_urlsafe(32)
        session[CSRF_SESSION_KEY] = token
    return token


def rotate_csrf_token() -> str:
    """Issue a brand-new CSRF token (call after login/session rotation)."""
    token = secrets.token_urlsafe(32)
    session[CSRF_SESSION_KEY] = token
    return token


def extract_request_csrf_token() -> str:
    """Read CSRF token from header (AJAX/FormData) or form body."""
    header_tok = request.headers.get(CSRF_HEADER_NAME)
    if header_tok:
        return header_tok.strip()
    form_tok = request.form.get(CSRF_FORM_FIELD)
    if form_tok:
        return form_tok.strip()
    return ""


def is_valid_csrf_token(submitted: str | None) -> bool:
    """Validate submitted token against session token in constant time."""
    expected = session.get(CSRF_SESSION_KEY)
    if not expected or not submitted or not isinstance(expected, str):
        return False
    return hmac.compare_digest(expected, submitted)


def is_authenticated() -> bool:
    """Return True if the current Flask session holds a logged-in user."""
    return bool(session.get("user_id"))


def csrf_error_response(message: str = "Invalid or missing CSRF token.") -> Any:
    """Return HTTP 403 JSON for API calls, or a safe HTTP 403 HTML page for forms."""
    if request.path.startswith("/api/"):
        return jsonify({"ok": False, "error": message}), 403
    html = (
        "<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'>"
        "<title>403 Forbidden — TrafficAI</title>"
        "<style>body{background:#060d1f;color:#f1f5f9;font-family:system-ui,sans-serif;"
        "display:grid;place-items:center;min-height:100vh;margin:0}"
        ".card{background:#0c1730;border:1px solid rgba(56,189,248,.25);border-radius:14px;"
        "padding:2rem;max-width:420px;text-align:center}"
        "a{color:#22d3ee;text-decoration:none;font-weight:600}</style></head>"
        f"<body><div class='card'><h2>Security Check Failed (403)</h2><p>{message}</p>"
        "<p>Please go back, refresh the page, and try again.</p>"
        f"<a href='{url_for('auth.login')}'>Return to Sign In</a></div></body></html>"
    )
    return html, 403
