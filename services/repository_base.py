"""Abstract repository contract for TailorBooking persistence adapters."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any


class BaseRepository(ABC):
    """Defines all CRUD and query access patterns for the 5 DynamoDB tables."""

    backend_name: str = "abstract"

    # ---------------- Customers ----------------
    @abstractmethod
    def get_customer_by_id(self, customer_id: str) -> dict[str, Any] | None: ...

    @abstractmethod
    def get_customer_by_email(self, email: str) -> dict[str, Any] | None: ...

    @abstractmethod
    def list_customers(self) -> list[dict[str, Any]]: ...

    @abstractmethod
    def save_customer(self, customer: dict[str, Any]) -> dict[str, Any]: ...

    @abstractmethod
    def update_customer(self, customer_id: str, updates: dict[str, Any]) -> dict[str, Any] | None: ...

    # ---------------- Tailors ----------------
    @abstractmethod
    def get_tailor_by_id(self, tailor_id: str) -> dict[str, Any] | None: ...

    @abstractmethod
    def get_tailor_by_email(self, email: str) -> dict[str, Any] | None: ...

    @abstractmethod
    def list_tailors(self, approval_status: str | None = None) -> list[dict[str, Any]]: ...

    @abstractmethod
    def save_tailor(self, tailor: dict[str, Any]) -> dict[str, Any]: ...

    @abstractmethod
    def update_tailor(self, tailor_id: str, updates: dict[str, Any]) -> dict[str, Any] | None: ...

    # ---------------- Orders ----------------
    @abstractmethod
    def get_order_by_id(self, order_id: str) -> dict[str, Any] | None: ...

    @abstractmethod
    def list_orders(self, status: str | None = None) -> list[dict[str, Any]]: ...

    @abstractmethod
    def list_orders_by_customer(self, customer_id: str) -> list[dict[str, Any]]: ...

    @abstractmethod
    def list_orders_by_tailor(self, tailor_id: str) -> list[dict[str, Any]]: ...

    @abstractmethod
    def save_order(self, order: dict[str, Any]) -> dict[str, Any]: ...

    @abstractmethod
    def update_order(self, order_id: str, updates: dict[str, Any]) -> dict[str, Any] | None: ...

    # ---------------- Feedback ----------------
    @abstractmethod
    def get_feedback_by_id(self, feedback_id: str) -> dict[str, Any] | None: ...

    @abstractmethod
    def list_feedback(self) -> list[dict[str, Any]]: ...

    @abstractmethod
    def list_feedback_by_customer(self, customer_id: str) -> list[dict[str, Any]]: ...

    @abstractmethod
    def list_feedback_by_order(self, order_id: str) -> list[dict[str, Any]]: ...

    @abstractmethod
    def save_feedback(self, feedback: dict[str, Any]) -> dict[str, Any]: ...

    @abstractmethod
    def update_feedback(self, feedback_id: str, updates: dict[str, Any]) -> dict[str, Any] | None: ...

    # ---------------- Escalations ----------------
    @abstractmethod
    def get_escalation_by_id(self, escalation_id: str) -> dict[str, Any] | None: ...

    @abstractmethod
    def list_escalations(self, status: str | None = None) -> list[dict[str, Any]]: ...

    @abstractmethod
    def list_escalations_by_customer(self, customer_id: str) -> list[dict[str, Any]]: ...

    @abstractmethod
    def save_escalation(self, escalation: dict[str, Any]) -> dict[str, Any]: ...

    @abstractmethod
    def update_escalation(
        self, escalation_id: str, updates: dict[str, Any]
    ) -> dict[str, Any] | None: ...

    # ---------------- Admin Identity (optional extension) ----------------
    @abstractmethod
    def get_admin_by_email(self, email: str) -> dict[str, Any] | None: ...

    @abstractmethod
    def save_admin(self, admin: dict[str, Any]) -> dict[str, Any]: ...
