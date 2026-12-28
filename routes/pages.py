"""Frontend page routes."""

from __future__ import annotations

from flask import Blueprint, redirect, render_template, request, url_for

from config import Config
from routes.auth import get_current_user

pages_bp = Blueprint("pages", __name__)


@pages_bp.route("/")
def index():
    user = get_current_user()
    if user is None:
        return redirect(url_for("auth.login", next=request.path))

    return render_template(
        "index.html",
        location_label=Config.location_label(),
        city_name=Config.CITY_NAME,
        state_name=Config.STATE_NAME,
        country_name=Config.COUNTRY_NAME,
        app_port=Config.PORT,
        enable_demo_mode=Config.ENABLE_DEMO_MODE,
        current_user=user,
    )
