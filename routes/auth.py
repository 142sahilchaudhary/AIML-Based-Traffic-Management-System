"""Authentication routes: Login, Signup, Forgot Password, and Logout.

Uses:
- Flask session authentication (cookie HttpOnly, SameSite=Lax)
- Centralized MongoDB (PyMongo) connection via database.get_collection()
- Unique index + DuplicateKeyError protection on email
- Werkzeug secure password hashing (never stores plain-text passwords)
- User role support (default: "operator")
"""

from __future__ import annotations

import logging
import re
from urllib.parse import urlsplit

from flask import (
    Blueprint,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from pymongo.errors import DuplicateKeyError
from werkzeug.security import check_password_hash, generate_password_hash

from config import Config
from database import get_collection
from database import is_connected as db_is_connected
from database.models import USERS, build_user_doc, utc_now
from security import rotate_csrf_token

logger = logging.getLogger(__name__)

auth_bp = Blueprint("auth", __name__)

EMAIL_REGEX = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MIN_PASSWORD_LENGTH = 8


def _is_safe_next_url(target: str | None) -> bool:
    """Allow only relative internal paths to prevent open redirects."""
    if not target:
        return False
    parsed = urlsplit(target)
    return not parsed.scheme and not parsed.netloc and target.startswith("/") and not target.startswith("//")


def _common_context() -> dict:
    return {
        "location_label": Config.location_label(),
        "app_port": Config.PORT,
        "db_connected": db_is_connected(),
    }


def _login_user(user_doc: dict, remember: bool = False) -> None:
    """Persist minimal user identity and role in Flask session and rotate CSRF token."""
    session.clear()
    session["user_id"] = str(user_doc["_id"])
    session["user_name"] = user_doc.get("full_name", "Operator")
    session["user_email"] = user_doc.get("email", "")
    session["user_role"] = user_doc.get("role", "operator")
    session.permanent = bool(remember)
    rotate_csrf_token()


def get_current_user() -> dict | None:
    """Return current session user dictionary, or None if unauthenticated."""
    uid = session.get("user_id")
    if not uid:
        return None
    return {
        "id": uid,
        "full_name": session.get("user_name", "Operator"),
        "email": session.get("user_email", ""),
        "role": session.get("user_role", "operator"),
    }


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    if get_current_user() is not None:
        return redirect(url_for("pages.index"))

    next_url = request.args.get("next") or request.form.get("next") or ""

    if request.method == "POST":
        email = (request.form.get("email") or "").strip().lower()
        password = request.form.get("password") or ""
        remember = bool(request.form.get("remember"))

        if not email or not password:
            flash("Please enter both your email address and password.", "danger")
            return render_template("login.html", email=email, next_url=next_url, **_common_context()), 400

        if not db_is_connected():
            flash(
                "MongoDB is not connected. Verify MongoDB is running and check MONGODB_URI in .env.",
                "warning",
            )
            return render_template("login.html", email=email, next_url=next_url, **_common_context()), 503

        try:
            users_col = get_collection(USERS)
            user_doc = users_col.find_one({"email": email})
            if (
                user_doc is None
                or not user_doc.get("is_active", True)
                or not check_password_hash(user_doc.get("password_hash", ""), password)
            ):
                flash("Invalid email or password.", "danger")
                return render_template("login.html", email=email, next_url=next_url, **_common_context()), 401

            users_col.update_one(
                {"_id": user_doc["_id"]},
                {"$set": {"last_login_at": utc_now()}},
            )
            _login_user(user_doc, remember=remember)
        except Exception as exc:
            logger.exception("Login database error: %s", exc)
            flash("An error occurred while verifying your credentials. Please try again.", "danger")
            return render_template("login.html", email=email, next_url=next_url, **_common_context()), 500

        target = next_url if _is_safe_next_url(next_url) else url_for("pages.index")
        return redirect(target)

    return render_template("login.html", email="", next_url=next_url, **_common_context())


@auth_bp.route("/signup", methods=["GET", "POST"])
def signup():
    if get_current_user() is not None:
        return redirect(url_for("pages.index"))

    if request.method == "POST":
        full_name = (request.form.get("full_name") or "").strip()
        email = (request.form.get("email") or "").strip().lower()
        password = request.form.get("password") or ""
        confirm_password = request.form.get("confirm_password") or ""

        ctx = {"full_name": full_name, "email": email, **_common_context()}

        if not full_name or len(full_name) < 2:
            flash("Please enter your full name (at least 2 characters).", "danger")
            return render_template("signup.html", **ctx), 400

        if len(full_name) > 120:
            flash("Full name must be 120 characters or fewer.", "danger")
            return render_template("signup.html", **ctx), 400

        if not email or not EMAIL_REGEX.match(email) or len(email) > 180:
            flash("Please enter a valid email address.", "danger")
            return render_template("signup.html", **ctx), 400

        if len(password) < MIN_PASSWORD_LENGTH:
            flash(f"Password must be at least {MIN_PASSWORD_LENGTH} characters long.", "danger")
            return render_template("signup.html", **ctx), 400

        if password != confirm_password:
            flash("Passwords do not match.", "danger")
            return render_template("signup.html", **ctx), 400

        if not db_is_connected():
            flash(
                "MongoDB is not connected. Verify MongoDB is running and check MONGODB_URI in .env.",
                "warning",
            )
            return render_template("signup.html", **ctx), 503

        try:
            users_col = get_collection(USERS)
            if users_col.find_one({"email": email}, {"_id": 1}) is not None:
                flash("An account with this email already exists. Please sign in instead.", "danger")
                return render_template("signup.html", **ctx), 409

            user_doc = build_user_doc(
                full_name=full_name,
                email=email,
                password_hash=generate_password_hash(password),
                role="operator",
            )
            users_col.insert_one(user_doc)
        except DuplicateKeyError:
            flash("An account with this email already exists. Please sign in instead.", "danger")
            return render_template("signup.html", **ctx), 409
        except Exception as exc:
            logger.exception("Signup database error: %s", exc)
            flash("Could not create account right now. Please try again.", "danger")
            return render_template("signup.html", **ctx), 500

        flash("Account created successfully! Please sign in with your email and password.", "success")
        return redirect(url_for("auth.login"))

    return render_template("signup.html", full_name="", email="", **_common_context())


@auth_bp.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    submitted = False
    email = ""
    if request.method == "POST":
        email = (request.form.get("email") or "").strip().lower()
        if not email or not EMAIL_REGEX.match(email):
            flash("Please enter a valid email address.", "danger")
            return render_template("forgot_password.html", email=email, submitted=False, **_common_context()), 400
        # Honest behavior: no SMTP server is configured in this local deployment,
        # so do NOT claim an email was actually sent or leak whether the account exists.
        submitted = True
        flash(
            "Automated email reset is not configured on this local server. "
            "Please contact your system administrator to reset the password in the database.",
            "info",
        )

    return render_template("forgot_password.html", email=email, submitted=submitted, **_common_context())


@auth_bp.route("/logout", methods=["POST"])
def logout():
    session.clear()
    rotate_csrf_token()
    flash("You have been signed out successfully.", "info")
    return redirect(url_for("auth.login"))
