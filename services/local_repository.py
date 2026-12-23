"""Thread-safe local repository adapter for development and testing (no AWS required)."""

from __future__ import annotations

import copy
import json
import os
import threading
from pathlib import Path
from typing import Any

from models.entities import utc_now_iso
from services.repository_base import BaseRepository


class LocalRepository(BaseRepository):
    """In-memory repository with optional JSON file snapshot persistence."""

    backend_name = "local"

    def __init__(self, data_file: str | None = None) -> None:
        self._lock = threading.RLock()
        self._data_file = Path(data_file) if data_file else None
        self._store: dict[str, dict[str, dict[str, Any]]] = {
            "customers": {},
            "tailors": {},
            "orders": {},
            "feedback": {},
            "escalations": {},
            "admins": {},
        }
        if self._data_file and self._data_file.exists():
            self._load_from_disk()

    def _load_from_disk(self) -> None:
        if not self._data_file:
            return
        with self._lock:
            try:
                raw = json.loads(self._data_file.read_text(encoding="utf-8"))
                for bucket in self._store:
                    if isinstance(raw.get(bucket), dict):
                        self._store[bucket] = raw[bucket]
            except (OSError, json.JSONDecodeError):
                pass

    def _persist(self) -> None:
        if not self._data_file:
            return
        self._data_file.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self._data_file.with_suffix(".tmp")
        tmp_path.write_text(json.dumps(self._store, indent=2), encoding="utf-8")
        os.replace(tmp_path, self._data_file)

    def is_empty(self) -> bool:
        with self._lock:
            return (
                not self._store["customers"]
                and not self._store["tailors"]
                and not self._store["orders"]
            )

    # ---------------- Customers ----------------
    def get_customer_by_id(self, customer_id: str) -> dict[str, Any] | None:
        with self._lock:
            item = self._store["customers"].get(customer_id)
            return copy.deepcopy(item) if item else None

    def get_customer_by_email(self, email: str) -> dict[str, Any] | None:
        target = email.strip().lower()
        with self._lock:
            for item in self._store["customers"].values():
                if item.get("email", "").lower() == target:
                    return copy.deepcopy(item)
        return None

    def list_customers(self) -> list[dict[str, Any]]:
        with self._lock:
            items = [copy.deepcopy(v) for v in self._store["customers"].values()]
        return sorted(items, key=lambda x: x.get("created_at", ""), reverse=True)

    def save_customer(self, customer: dict[str, Any]) -> dict[str, Any]:
        record = copy.deepcopy(customer)
        record["email"] = record["email"].strip().lower()
        with self._lock:
            self._store["customers"][record["customer_id"]] = record
            self._persist()
        return copy.deepcopy(record)

    def update_customer(self, customer_id: str, updates: dict[str, Any]) -> dict[str, Any] | None:
        with self._lock:
            existing = self._store["customers"].get(customer_id)
            if not existing:
                return None
            existing.update(copy.deepcopy(updates))
            if "email" in existing:
                existing["email"] = existing["email"].strip().lower()
            existing["updated_at"] = utc_now_iso()
            self._persist()
            return copy.deepcopy(existing)

    # ---------------- Tailors ----------------
    def get_tailor_by_id(self, tailor_id: str) -> dict[str, Any] | None:
        with self._lock:
            item = self._store["tailors"].get(tailor_id)
            return copy.deepcopy(item) if item else None

    def get_tailor_by_email(self, email: str) -> dict[str, Any] | None:
        target = email.strip().lower()
        with self._lock:
            for item in self._store["tailors"].values():
                if item.get("email", "").lower() == target:
                    return copy.deepcopy(item)
        return None

    def list_tailors(self, approval_status: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            items = [
                copy.deepcopy(v)
                for v in self._store["tailors"].values()
                if not approval_status or v.get("approval_status") == approval_status
            ]
        return sorted(items, key=lambda x: x.get("created_at", ""), reverse=True)

    def save_tailor(self, tailor: dict[str, Any]) -> dict[str, Any]:
        record = copy.deepcopy(tailor)
        record["email"] = record["email"].strip().lower()
        with self._lock:
            self._store["tailors"][record["tailor_id"]] = record
            self._persist()
        return copy.deepcopy(record)

    def update_tailor(self, tailor_id: str, updates: dict[str, Any]) -> dict[str, Any] | None:
        with self._lock:
            existing = self._store["tailors"].get(tailor_id)
            if not existing:
                return None
            existing.update(copy.deepcopy(updates))
            existing["updated_at"] = utc_now_iso()
            self._persist()
            return copy.deepcopy(existing)

    # ---------------- Orders ----------------
    def get_order_by_id(self, order_id: str) -> dict[str, Any] | None:
        with self._lock:
            item = self._store["orders"].get(order_id)
            return copy.deepcopy(item) if item else None

    def list_orders(self, status: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            items = [
                copy.deepcopy(v)
                for v in self._store["orders"].values()
                if not status or v.get("status") == status
            ]
        return sorted(items, key=lambda x: x.get("created_at", ""), reverse=True)

    def list_orders_by_customer(self, customer_id: str) -> list[dict[str, Any]]:
        with self._lock:
            items = [
                copy.deepcopy(v)
                for v in self._store["orders"].values()
                if v.get("customer_id") == customer_id
            ]
        return sorted(items, key=lambda x: x.get("created_at", ""), reverse=True)

    def list_orders_by_tailor(self, tailor_id: str) -> list[dict[str, Any]]:
        with self._lock:
            items = [
                copy.deepcopy(v)
                for v in self._store["orders"].values()
                if v.get("tailor_id") == tailor_id
            ]
        return sorted(items, key=lambda x: (x.get("pickup_date", "9999-12-31"), x.get("created_at", "")))

    def save_order(self, order: dict[str, Any]) -> dict[str, Any]:
        record = copy.deepcopy(order)
        with self._lock:
            self._store["orders"][record["order_id"]] = record
            self._persist()
        return copy.deepcopy(record)

    def update_order(self, order_id: str, updates: dict[str, Any]) -> dict[str, Any] | None:
        with self._lock:
            existing = self._store["orders"].get(order_id)
            if not existing:
                return None
            existing.update(copy.deepcopy(updates))
            existing["updated_at"] = utc_now_iso()
            self._persist()
            return copy.deepcopy(existing)

    # ---------------- Feedback ----------------
    def get_feedback_by_id(self, feedback_id: str) -> dict[str, Any] | None:
        with self._lock:
            item = self._store["feedback"].get(feedback_id)
            return copy.deepcopy(item) if item else None

    def list_feedback(self) -> list[dict[str, Any]]:
        with self._lock:
            items = [copy.deepcopy(v) for v in self._store["feedback"].values()]
        return sorted(items, key=lambda x: x.get("created_at", ""), reverse=True)

    def list_feedback_by_customer(self, customer_id: str) -> list[dict[str, Any]]:
        with self._lock:
            items = [
                copy.deepcopy(v)
                for v in self._store["feedback"].values()
                if v.get("customer_id") == customer_id
            ]
        return sorted(items, key=lambda x: x.get("created_at", ""), reverse=True)

    def list_feedback_by_order(self, order_id: str) -> list[dict[str, Any]]:
        with self._lock:
            items = [
                copy.deepcopy(v)
                for v in self._store["feedback"].values()
                if v.get("order_id") == order_id
            ]
        return sorted(items, key=lambda x: x.get("created_at", ""), reverse=True)

    def save_feedback(self, feedback: dict[str, Any]) -> dict[str, Any]:
        record = copy.deepcopy(feedback)
        with self._lock:
            self._store["feedback"][record["feedback_id"]] = record
            self._persist()
        return copy.deepcopy(record)

    def update_feedback(self, feedback_id: str, updates: dict[str, Any]) -> dict[str, Any] | None:
        with self._lock:
            existing = self._store["feedback"].get(feedback_id)
            if not existing:
                return None
            existing.update(copy.deepcopy(updates))
            self._persist()
            return copy.deepcopy(existing)

    # ---------------- Escalations ----------------
    def get_escalation_by_id(self, escalation_id: str) -> dict[str, Any] | None:
        with self._lock:
            item = self._store["escalations"].get(escalation_id)
            return copy.deepcopy(item) if item else None

    def list_escalations(self, status: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            items = [
                copy.deepcopy(v)
                for v in self._store["escalations"].values()
                if not status or v.get("status") == status
            ]
        return sorted(items, key=lambda x: x.get("created_at", ""), reverse=True)

    def list_escalations_by_customer(self, customer_id: str) -> list[dict[str, Any]]:
        with self._lock:
            items = [
                copy.deepcopy(v)
                for v in self._store["escalations"].values()
                if v.get("customer_id") == customer_id
            ]
        return sorted(items, key=lambda x: x.get("created_at", ""), reverse=True)

    def save_escalation(self, escalation: dict[str, Any]) -> dict[str, Any]:
        record = copy.deepcopy(escalation)
        with self._lock:
            self._store["escalations"][record["escalation_id"]] = record
            self._persist()
        return copy.deepcopy(record)

    def update_escalation(
        self, escalation_id: str, updates: dict[str, Any]
    ) -> dict[str, Any] | None:
        with self._lock:
            existing = self._store["escalations"].get(escalation_id)
            if not existing:
                return None
            existing.update(copy.deepcopy(updates))
            existing["updated_at"] = utc_now_iso()
            self._persist()
            return copy.deepcopy(existing)

    # ---------------- Admins ----------------
    def get_admin_by_email(self, email: str) -> dict[str, Any] | None:
        target = email.strip().lower()
        with self._lock:
            item = self._store["admins"].get(target)
            return copy.deepcopy(item) if item else None

    def save_admin(self, admin: dict[str, Any]) -> dict[str, Any]:
        record = copy.deepcopy(admin)
        record["email"] = record["email"].strip().lower()
        with self._lock:
            self._store["admins"][record["email"]] = record
            self._persist()
        return copy.deepcopy(record)
