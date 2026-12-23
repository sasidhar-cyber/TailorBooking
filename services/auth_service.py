"""Authentication, authorization, session, and server-side validation helpers."""

from __future__ import annotations

import re
from datetime import date
from functools import wraps
from typing import Any, Callable
from urllib.parse import urljoin, urlparse

from flask import (
    abort,
    current_app,
    flash,
    redirect,
    request,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash

from models.constants import ROLE_ADMIN, ROLE_CUSTOMER, ROLE_TAILOR

EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
PHONE_RE = re.compile(r"^[0-9+\-\s()]{7,20}$")


def hash_password(plain_password: str) -> str:
    """Hash a password using Werkzeug's PBKDF2/scrypt implementation."""
    return generate_password_hash(plain_password, method="scrypt")


def verify_password(password_hash: str, plain_password: str) -> bool:
    """Verify a plaintext password against a stored Werkzeug hash."""
    if not password_hash or not plain_password:
        return False
    return check_password_hash(password_hash, plain_password)


def is_valid_email(email: str) -> bool:
    return bool(email and EMAIL_RE.match(email.strip()))


def is_valid_phone(phone: str) -> bool:
    if not phone:
        return True
    return bool(PHONE_RE.match(phone.strip()))


def validate_password_strength(password: str) -> str | None:
    """Return an error message if password is too weak, otherwise None."""
    if not password or len(password) < 8:
        return "Password must be at least 8 characters long."
    if not any(ch.isalpha() for ch in password) or not any(ch.isdigit() for ch in password):
        return "Password must contain both letters and numbers."
    return None


def parse_iso_date(value: str) -> date | None:
    """Parse YYYY-MM-DD safely."""
    if not value:
        return None
    try:
        return date.fromisoformat(value.strip())
    except ValueError:
        return None


def sanitize_text(value: str | None, max_len: int = 500) -> str:
    if not value:
        return ""
    return " ".join(value.strip().split())[:max_len]


def is_safe_url(target: str | None) -> bool:
    """Ensure redirect targets stay on the same host."""
    if not target:
        return False
    ref_url = urlparse(request.host_url)
    test_url = urlparse(urljoin(request.host_url, target))
    return test_url.scheme in ("http", "https") and ref_url.netloc == test_url.netloc


def login_user_session(
    *,
    user_id: str,
    role: str,
    full_name: str,
    email: str,
) -> None:
    """Populate a clean, rotated session for the authenticated user."""
    session.clear()
    session.permanent = True
    session["user_id"] = user_id
    session["role"] = role
    session["full_name"] = full_name
    session["email"] = email.lower()


def logout_user_session() -> None:
    """Clear the active user session completely."""
    session.clear()


def current_user() -> dict[str, Any] | None:
    """Return the active session identity or None if unauthenticated."""
    user_id = session.get("user_id")
    role = session.get("role")
    if not user_id or not role:
        return None
    return {
        "user_id": user_id,
        "role": role,
        "full_name": session.get("full_name", "User"),
        "email": session.get("email", ""),
    }


def dashboard_url_for_role(role: str | None) -> str:
    if role == ROLE_CUSTOMER:
        return url_for("customer.dashboard")
    if role == ROLE_TAILOR:
        return url_for("tailor.dashboard")
    if role == ROLE_ADMIN:
        return url_for("admin.dashboard")
    return url_for("main.index")


def login_required(view: Callable[..., Any]) -> Callable[..., Any]:
    """Require any authenticated user session."""

    @wraps(view)
    def wrapped(*args: Any, **kwargs: Any) -> Any:
        if current_user() is None:
            flash("Please sign in to access your workspace.", "warning")
            return redirect(url_for("auth.login", next=request.path))
        return view(*args, **kwargs)

    return wrapped


def role_required(*allowed_roles: str) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Require authentication and membership in one of allowed_roles."""

    def decorator(view: Callable[..., Any]) -> Callable[..., Any]:
        @wraps(view)
        def wrapped(*args: Any, **kwargs: Any) -> Any:
            user = current_user()
            if user is None:
                flash("Please sign in to continue.", "warning")
                return redirect(url_for("auth.login", next=request.path))
            if user["role"] not in allowed_roles:
                current_app.logger.warning(
                    "Unauthorized role access attempt: user=%s role=%s path=%s",
                    user["user_id"],
                    user["role"],
                    request.path,
                )
                abort(403)
            return view(*args, **kwargs)

        return wrapped

    return decorator
