"""Public routes: landing page and health endpoint."""

from __future__ import annotations

from flask import Blueprint, current_app, jsonify, render_template

from models.constants import APPROVAL_APPROVED, SERVICE_CATALOG
from services.data_service import get_repo

main_bp = Blueprint("main", __name__)


@main_bp.route("/")
def index() -> str:
    repo = get_repo()
    approved_tailors = repo.list_tailors(approval_status=APPROVAL_APPROVED)
    return render_template(
        "index.html",
        services=SERVICE_CATALOG,
        tailor_count=len(approved_tailors),
        featured_tailors=approved_tailors[:3],
    )


@main_bp.route("/health")
def health() -> tuple[object, int]:
    """Readiness probe for AWS EC2 / load balancer checks."""
    return (
        jsonify(
            {
                "status": "ok",
                "app": current_app.config.get("APP_NAME", "TailorBooking"),
                "backend": current_app.config.get("DATA_BACKEND", "local"),
                "sns_enabled": bool(current_app.config.get("SNS_ENABLED", False)),
            }
        ),
        200,
    )
