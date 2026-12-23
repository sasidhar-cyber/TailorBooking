"""Application factory and WSGI entry point for TailorBooking."""

from __future__ import annotations

import logging
import os
from typing import Any

from dotenv import load_dotenv
from flask import Flask, jsonify, render_template, request
from flask_wtf.csrf import CSRFError, CSRFProtect

load_dotenv()

from config import get_config
from models.constants import (
    ROLE_ADMIN,
    ROLE_CUSTOMER,
    ROLE_TAILOR,
    SERVICE_CATALOG,
)
from routes.admin import admin_bp
from routes.api import api_bp
from routes.auth import auth_bp
from routes.customer import customer_bp
from routes.main import main_bp
from routes.tailor import tailor_bp
from services.auth_service import current_user, dashboard_url_for_role
from services.data_service import init_data_service
from services.notification_service import init_notification_service

csrf = CSRFProtect()


def _configure_logging(app: Flask) -> None:
    if not app.debug and not app.testing:
        handler = logging.StreamHandler()
        handler.setFormatter(
            logging.Formatter("[%(asctime)s] %(levelname)s in %(module)s: %(message)s")
        )
        app.logger.addHandler(handler)
    app.logger.setLevel(logging.INFO)


def _register_context_processors(app: Flask) -> None:
    @app.context_processor
    def inject_globals() -> dict[str, Any]:
        user = current_user()
        return {
            "app_name": app.config.get("APP_NAME", "TailorBooking"),
            "app_tagline": app.config.get("APP_TAGLINE", ""),
            "active_user": user,
            "dashboard_url": dashboard_url_for_role(user["role"]) if user else None,
            "data_backend": app.config.get("DATA_BACKEND", "local"),
            "sns_enabled": app.config.get("SNS_ENABLED", False),
            "api_base_url": app.config.get("API_BASE_URL", ""),
            "is_dev": app.config.get("ENV_NAME") == "development",
            "ROLE_CUSTOMER": ROLE_CUSTOMER,
            "ROLE_TAILOR": ROLE_TAILOR,
            "ROLE_ADMIN": ROLE_ADMIN,
            "featured_services": SERVICE_CATALOG,
        }


def _register_template_filters(app: Flask) -> None:
    badge_map = {
        "pending": "badge-status-pending",
        "confirmed": "badge-status-confirmed",
        "assigned": "badge-status-assigned",
        "in progress": "badge-status-progress",
        "ready for fitting": "badge-status-fitting",
        "ready for delivery": "badge-status-ready",
        "completed": "badge-status-completed",
        "cancelled": "badge-status-cancelled",
        "approved": "badge-status-completed",
        "rejected": "badge-status-cancelled",
        "open": "badge-status-cancelled",
        "in review": "badge-status-pending",
        "escalated": "badge-status-fitting",
        "resolved": "badge-status-completed",
        "closed": "badge-status-neutral",
        "low": "badge-status-neutral",
        "medium": "badge-status-pending",
        "high": "badge-status-fitting",
        "critical": "badge-status-cancelled",
        "available": "badge-status-completed",
        "busy": "badge-status-pending",
        "unavailable": "badge-status-neutral",
    }

    @app.template_filter("status_badge")
    def status_badge_filter(value: str | None) -> str:
        if not value:
            return "badge-status-neutral"
        return badge_map.get(value.strip().lower(), "badge-status-neutral")

    @app.template_filter("inr")
    def inr_filter(value: float | int | None) -> str:
        try:
            num = float(value or 0)
            return f"₹{num:,.0f}" if num.is_integer() else f"₹{num:,.2f}"
        except (TypeError, ValueError):
            return "₹0"

    @app.template_filter("short_dt")
    def short_dt_filter(value: str | None) -> str:
        if not value:
            return "—"
        return value.replace("T", " ")[:16]


def _is_api_request() -> bool:
    return request.path.startswith("/api/")


def _register_error_handlers(app: Flask) -> None:
    @app.errorhandler(CSRFError)
    def csrf_error(err: Any) -> Any:
        if _is_api_request():
            return jsonify({"error": f"CSRF validation failed: {err.description}"}), 400
        return err.get_response()

    @app.errorhandler(403)
    def forbidden(_err: Any) -> Any:
        if _is_api_request():
            return jsonify({"error": "Access forbidden."}), 403
        return render_template("errors/403.html"), 403

    @app.errorhandler(404)
    def not_found(_err: Any) -> Any:
        if _is_api_request():
            return jsonify({"error": "Resource not found."}), 404
        return render_template("errors/404.html"), 404

    @app.errorhandler(500)
    def server_error(err: Any) -> Any:
        try:
            notifier = app.extensions.get("notifications")
            if notifier is not None:
                safe_endpoint = request.endpoint or "unmatched_route"
                notifier.notify_system_error(
                    f"HTTP 500 ({safe_endpoint})",
                    type(err).__name__,
                )
        except Exception:
            pass
        if _is_api_request():
            return jsonify({"error": "An unexpected server error occurred."}), 500
        return render_template("errors/500.html"), 500


def _register_cors(app: Flask) -> None:
    """Allow CORS strictly for exact configured frontend origins on /api/*."""

    @app.before_request
    def handle_preflight() -> Any:
        if not _is_api_request() or request.method != "OPTIONS":
            return None
        origin = (request.headers.get("Origin") or "").rstrip("/")
        allowed = app.config.get("CORS_ALLOWED_ORIGINS") or ()
        if not origin or origin not in allowed:
            return ("", 204)
        response = app.make_response(("", 204))
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Access-Control-Allow-Credentials"] = "true"
        response.headers["Access-Control-Allow-Headers"] = "Content-Type, X-CSRFToken"
        response.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, PATCH, DELETE, OPTIONS"
        response.headers["Vary"] = "Origin"
        return response

    @app.after_request
    def apply_cors_headers(response: Any) -> Any:
        if _is_api_request():
            origin = (request.headers.get("Origin") or "").rstrip("/")
            allowed = app.config.get("CORS_ALLOWED_ORIGINS") or ()
            if origin and origin in allowed:
                response.headers["Access-Control-Allow-Origin"] = origin
                response.headers["Access-Control-Allow-Credentials"] = "true"
                response.headers["Vary"] = "Origin"
        return response


def _register_security_headers(app: Flask) -> None:
    @app.after_request
    def apply_headers(response: Any) -> Any:
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        return response


def create_app(
    config_name: str | None = None,
    config_overrides: dict[str, Any] | None = None,
) -> Flask:
    """Create and configure the TailorBooking Flask application."""
    app = Flask(__name__)
    cfg = get_config(config_name)
    app.config.from_object(cfg)

    if config_overrides:
        app.config.update(config_overrides)

    if app.config.get("ENV_NAME") == "production" and not app.config.get("SECRET_KEY"):
        raise RuntimeError(
            "SECRET_KEY environment variable must be set when running in production."
        )

    _configure_logging(app)
    csrf.init_app(app)
    init_data_service(app)
    init_notification_service(app)

    # Register blueprints
    app.register_blueprint(main_bp)
    app.register_blueprint(auth_bp)
    app.register_blueprint(customer_bp)
    app.register_blueprint(tailor_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(api_bp)

    _register_context_processors(app)
    _register_template_filters(app)
    _register_error_handlers(app)
    _register_cors(app)
    _register_security_headers(app)

    return app


app = create_app()


if __name__ == "__main__":
    host = os.environ.get("FLASK_HOST", "127.0.0.1")
    port = int(os.environ.get("FLASK_PORT", "5000"))
    app.run(host=host, port=port, debug=app.config.get("DEBUG", False))
