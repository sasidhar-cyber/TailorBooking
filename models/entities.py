"""Entity dataclasses and DynamoDB-compatible serialization helpers."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _to_plain(value: Any) -> Any:
    """Recursively convert DynamoDB Decimal values to standard int/float."""
    if isinstance(value, Decimal):
        return int(value) if value % 1 == 0 else float(value)
    if isinstance(value, dict):
        return {k: _to_plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_to_plain(item) for item in value]
    return value


def _to_dynamo(value: Any) -> Any:
    """Recursively convert Python float values to Decimal for DynamoDB."""
    if isinstance(value, bool):
        return value
    if isinstance(value, float):
        return Decimal(str(value))
    if isinstance(value, dict):
        return {k: _to_dynamo(v) for k, v in value.items() if v is not None}
    if isinstance(value, list):
        return [_to_dynamo(item) for item in value]
    return value


def to_dynamo_item(data: dict[str, Any]) -> dict[str, Any]:
    """Prepare a dict for DynamoDB put_item (drops None/empty GSI keys)."""
    cleaned: dict[str, Any] = {}
    for k, v in data.items():
        if v is None:
            continue
        cleaned[k] = _to_dynamo(v)
    return cleaned


def from_dynamo_item(item: dict[str, Any] | None) -> dict[str, Any] | None:
    """Normalize DynamoDB item back into plain Python types."""
    if item is None:
        return None
    return _to_plain(item)


@dataclass
class Customer:
    customer_id: str
    full_name: str
    email: str
    password_hash: str
    phone: str = ""
    address: str = ""
    city: str = ""
    postal_code: str = ""
    measurements: dict[str, Any] = field(default_factory=dict)
    measurement_unit: str = "inches"
    measurement_notes: str = ""
    measurements_updated_at: str = ""
    role: str = "customer"
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Tailor:
    tailor_id: str
    full_name: str
    email: str
    password_hash: str
    phone: str = ""
    specialty: str = "Bespoke Suits"
    experience_years: int = 0
    shop_address: str = ""
    bio: str = ""
    approval_status: str = "pending"
    availability_status: str = "Available"
    rating: float = 0.0
    completed_orders: int = 0
    role: str = "tailor"
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Order:
    order_id: str
    customer_id: str
    customer_name: str
    customer_email: str
    service_type: str
    service_category: str
    garment_description: str
    fabric_type: str = "Customer Provided"
    fabric_source: str = "Customer Provided"
    fabric_color: str = ""
    garment_quantity: int = 1
    design_preferences: str = ""
    appointment_date: str = ""
    appointment_slot: str = ""
    pickup_date: str = ""
    delivery_date: str = ""
    pickup_address: str = ""
    estimated_price: float = 0.0
    status: str = "Pending"
    progress_percent: int = 10
    progress_note: str = "Order received and awaiting confirmation."
    tailor_id: str = ""
    tailor_name: str = ""
    measurement_snapshot: dict[str, Any] = field(default_factory=dict)
    special_instructions: str = ""
    status_history: list[dict[str, Any]] = field(default_factory=list)
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Feedback:
    feedback_id: str
    order_id: str
    customer_id: str
    customer_name: str
    tailor_id: str
    tailor_name: str
    rating: int
    comments: str
    admin_response: str = ""
    created_at: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Escalation:
    escalation_id: str
    order_id: str
    customer_id: str
    customer_name: str
    category: str
    priority: str
    subject: str
    description: str
    status: str = "Open"
    admin_notes: str = ""
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
