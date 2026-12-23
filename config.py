"""Configuration classes for TailorBooking across environments."""

from __future__ import annotations

import os
import secrets
from datetime import timedelta


def _to_bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


class BaseConfig:
    """Shared base configuration."""

    APP_NAME = "TailorBooking"
    APP_TAGLINE = "Bespoke Tailoring, Perfected on the Cloud"

    # Security & sessions
    SECRET_KEY = os.environ.get("SECRET_KEY") or ""
    WTF_CSRF_ENABLED = True
    WTF_CSRF_TIME_LIMIT = 3600
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = _to_bool(os.environ.get("SESSION_COOKIE_SECURE"), False)
    PERMANENT_SESSION_LIFETIME = timedelta(hours=8)
    MAX_CONTENT_LENGTH = 2 * 1024 * 1024  # 2 MB request limit

    # Data backend selection: 'local' or 'dynamodb'
    DATA_BACKEND = os.environ.get("DATA_BACKEND", "local").strip().lower()
    LOCAL_DATA_FILE = os.environ.get("LOCAL_DATA_FILE", "").strip() or None
    ENABLE_SEED_DATA = _to_bool(os.environ.get("ENABLE_SEED_DATA"), True)

    # Admin & local seed accounts (passwords always supplied via env)
    ADMIN_EMAIL = os.environ.get("ADMIN_EMAIL", "admin@tailorbooking.local").strip().lower()
    SEED_ADMIN_PASSWORD = os.environ.get("SEED_ADMIN_PASSWORD", "")
    SEED_TAILOR_PASSWORD = os.environ.get("SEED_TAILOR_PASSWORD", "")
    SEED_CUSTOMER_PASSWORD = os.environ.get("SEED_CUSTOMER_PASSWORD", "")

    # AWS configuration (uses EC2 IAM instance role / default boto3 credential chain)
    AWS_REGION = os.environ.get("AWS_REGION", "ap-south-1")
    DYNAMODB_TABLE_PREFIX = os.environ.get("DYNAMODB_TABLE_PREFIX", "")
    DYNAMODB_CUSTOMERS_TABLE = os.environ.get(
        "DYNAMODB_CUSTOMERS_TABLE", f"{DYNAMODB_TABLE_PREFIX}Customers"
    )
    DYNAMODB_TAILORS_TABLE = os.environ.get(
        "DYNAMODB_TAILORS_TABLE", f"{DYNAMODB_TABLE_PREFIX}Tailors"
    )
    DYNAMODB_ORDERS_TABLE = os.environ.get(
        "DYNAMODB_ORDERS_TABLE", f"{DYNAMODB_TABLE_PREFIX}Orders"
    )
    DYNAMODB_FEEDBACK_TABLE = os.environ.get(
        "DYNAMODB_FEEDBACK_TABLE", f"{DYNAMODB_TABLE_PREFIX}Feedback"
    )
    DYNAMODB_ESCALATIONS_TABLE = os.environ.get(
        "DYNAMODB_ESCALATIONS_TABLE", f"{DYNAMODB_TABLE_PREFIX}Escalations"
    )
    DYNAMODB_ENDPOINT_URL = os.environ.get("DYNAMODB_ENDPOINT_URL", "").strip() or None

    # Amazon SNS configuration
    SNS_ENABLED = _to_bool(os.environ.get("SNS_ENABLED"), False)
    SNS_CONFIRMATIONS_TOPIC_NAME = (
        os.environ.get("SNS_CONFIRMATIONS_TOPIC_NAME", "TailorBookingConfirmations").strip()
        or "TailorBookingConfirmations"
    )
    SNS_TOPIC_ARN = os.environ.get("SNS_TOPIC_ARN", "").strip() or None
    # Opt-in per-recipient private SNS topics (prevents cross-customer PII broadcast)
    SNS_RECIPIENT_ISOLATION_ENABLED = _to_bool(
        os.environ.get("SNS_RECIPIENT_ISOLATION_ENABLED"), False
    )
    SNS_RECIPIENT_TOPIC_PREFIX = (
        os.environ.get("SNS_RECIPIENT_TOPIC_PREFIX", "TailorBooking_").strip()
        or "TailorBooking_"
    )

    # Frontend API base URL (empty string = same-origin /api) and strict CORS allowlist
    API_BASE_URL = os.environ.get("API_BASE_URL", "").strip().rstrip("/")
    CORS_ALLOWED_ORIGINS = tuple(
        origin.strip().rstrip("/")
        for origin in os.environ.get("CORS_ALLOWED_ORIGINS", "").split(",")
        if origin.strip() and origin.strip() != "*"
    )


class DevelopmentConfig(BaseConfig):
    """Local development configuration (no AWS credentials required)."""

    DEBUG = True
    TESTING = False
    ENV_NAME = "development"
    SECRET_KEY = os.environ.get("SECRET_KEY") or secrets.token_hex(32)


class TestingConfig(BaseConfig):
    """Automated test configuration."""

    DEBUG = False
    TESTING = True
    ENV_NAME = "testing"
    SECRET_KEY = os.environ.get("SECRET_KEY") or secrets.token_hex(32)
    DATA_BACKEND = "local"
    LOCAL_DATA_FILE = None
    ENABLE_SEED_DATA = False
    SNS_ENABLED = False
    SESSION_COOKIE_SECURE = False


class ProductionConfig(BaseConfig):
    """Hardened production configuration for EC2 + Gunicorn deployment."""

    DEBUG = False
    TESTING = False
    ENV_NAME = "production"
    SESSION_COOKIE_SECURE = _to_bool(os.environ.get("SESSION_COOKIE_SECURE"), True)
    SESSION_COOKIE_SAMESITE = "Strict"
    PREFERRED_URL_SCHEME = "https"
    ENABLE_SEED_DATA = _to_bool(os.environ.get("ENABLE_SEED_DATA"), False)


CONFIG_MAP = {
    "development": DevelopmentConfig,
    "testing": TestingConfig,
    "production": ProductionConfig,
}


def get_config(config_name: str | None = None) -> type[BaseConfig]:
    """Resolve configuration class by name or FLASK_ENV."""
    name = (config_name or os.environ.get("FLASK_ENV") or "development").strip().lower()
    return CONFIG_MAP.get(name, DevelopmentConfig)
