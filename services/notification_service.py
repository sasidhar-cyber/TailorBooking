"""Notification service for customer, tailor, and admin alerts.

Uses the existing configured Amazon SNS transport when SNS_ENABLED=true and
SNS_TOPIC_ARN is set. When disabled (local development / tests), notifications
are captured in memory and logged cleanly without requiring AWS credentials.

Important transport note:
    An Amazon SNS topic broadcasts to confirmed topic subscribers (it does not
    deliver directly to arbitrary customer or tailor email addresses unless a
    per-recipient provider such as Amazon SES or SMTP is configured). Every
    message therefore includes structured SNS MessageAttributes (event_type,
    recipient_role, recipient_email, order_id) so subscription filter policies
    can route events, and records ``delivery_scope="topic_broadcast"`` rather
    than claiming direct individual inbox delivery.
"""

from __future__ import annotations

import hashlib
import re
import threading
import time
from collections import OrderedDict, deque
from typing import Any

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from flask import Flask, current_app

from models.entities import utc_now_iso
from services.email_templates import (
    build_order_detail_rows,
    render_email_html,
    render_email_text,
)

_SNS_BOTO_CONFIG = Config(
    retries={"total_max_attempts": 3, "mode": "adaptive"},
    connect_timeout=5,
    read_timeout=10,
)

_WHITESPACE_RE = re.compile(r"\s+")
_DEDUPE_MAX_ENTRIES = 1000
_DEDUPE_WINDOW_SECONDS = 300.0
_SENT_LOG_MAX_ENTRIES = 500

STATUS_EVENT_MAP: dict[str, tuple[str, str]] = {
    "Pending": ("ORDER_PENDING", "Order Pending Review"),
    "Confirmed": ("ORDER_CONFIRMED", "Booking Confirmed"),
    "Assigned": ("ORDER_ASSIGNED", "Tailor Assigned"),
    "In Progress": ("ORDER_STITCHING_STARTED", "Stitching In Progress"),
    "Ready for Fitting": ("ORDER_READY_FOR_FITTING", "Ready for Trial Fitting"),
    "Ready for Delivery": ("ORDER_READY_FOR_DELIVERY", "Ready for Pickup / Delivery"),
    "Completed": ("ORDER_COMPLETED", "Order Completed"),
    "Cancelled": ("ORDER_CANCELLED", "Booking Cancelled"),
}


def _short_hash(text: str) -> str:
    """Return a short deterministic SHA-256 hex digest of normalized text."""
    normalized = _WHITESPACE_RE.sub(" ", str(text or "")).strip()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:12]


def _clean_subject(subject: str) -> str:
    """Make subject lines single-line, ASCII-safe, and within SNS 100-char limit."""
    cleaned = _WHITESPACE_RE.sub(" ", (subject or "").replace("\r", " ").replace("\n", " ")).strip()
    ascii_safe = cleaned.encode("ascii", errors="ignore").decode("ascii").strip() or "TailorBooking Update"
    return ascii_safe[:99]


class NotificationService:
    """Dispatches structured, deduplicated role-based notifications."""

    def __init__(
        self,
        *,
        enabled: bool = False,
        topic_arn: str | None = None,
        region_name: str = "ap-south-1",
        admin_email: str = "",
        confirmations_topic_name: str = "TailorBookingConfirmations",
        recipient_isolation_enabled: bool = False,
        recipient_topic_prefix: str = "TailorBooking_",
        sns_client: Any | None = None,
        logger: Any | None = None,
    ) -> None:
        self.enabled = enabled
        self.topic_arn = topic_arn
        self.region_name = region_name
        self.admin_email = (admin_email or "").strip().lower()
        self.confirmations_topic_name = confirmations_topic_name
        self.recipient_isolation_enabled = recipient_isolation_enabled
        self.recipient_topic_prefix = re.sub(r"[^A-Za-z0-9_-]", "", recipient_topic_prefix) or "TailorBooking_"
        self._logger = logger
        self._sns_client = sns_client
        self._lock = threading.RLock()
        self._dedupe_cache: OrderedDict[str, float] = OrderedDict()
        self.sent_log: deque[dict[str, Any]] = deque(maxlen=_SENT_LOG_MAX_ENTRIES)

    def build_recipient_topic_name(
        self,
        recipient_role: str,
        recipient_email: str,
        recipient_id: str = "",
    ) -> str:
        """Build a deterministic, non-PII SNS topic name for one recipient."""
        role_token = re.sub(r"[^a-z0-9]", "", (recipient_role or "user").lower()) or "user"
        identity_basis = f"{role_token}:{(recipient_id or '').strip().lower()}:{(recipient_email or '').strip().lower()}"
        digest = hashlib.sha256(identity_basis.encode("utf-8")).hexdigest()[:16]
        return f"{self.recipient_topic_prefix}{role_token}_{digest}"[:256]

    def _list_topic_subscriptions(self, topic_arn: str) -> list[dict[str, Any]]:
        client = self._get_client()
        subs: list[dict[str, Any]] = []
        resp = client.list_subscriptions_by_topic(TopicArn=topic_arn)
        subs.extend(resp.get("Subscriptions", []))
        while resp.get("NextToken"):
            resp = client.list_subscriptions_by_topic(
                TopicArn=topic_arn, NextToken=resp["NextToken"]
            )
            subs.extend(resp.get("Subscriptions", []))
        return subs

    def ensure_recipient_subscription(
        self,
        *,
        recipient_role: str,
        recipient_email: str,
        recipient_id: str = "",
    ) -> dict[str, Any]:
        """Ensure an isolated single-recipient SNS topic & email subscription exist.

        Fail-closed privacy invariant:
            - Never reuses the shared admin topic (self.topic_arn).
            - Rejects publishing if any unexpected email subscriber is present.
            - Calls sns.subscribe(Protocol='email') only when no subscription exists
              for this recipient, leaving confirmation to AWS double opt-in.
        """
        recipient = (recipient_email or "").strip().lower()
        if not recipient:
            return {"status": "skipped_no_recipient", "topic_arn": None, "topic_name": ""}

        topic_name = self.build_recipient_topic_name(recipient_role, recipient, recipient_id)
        if not self.enabled:
            return {"status": "simulated", "topic_arn": None, "topic_name": topic_name}

        client = self._get_client()
        try:
            created = client.create_topic(
                Name=topic_name,
                Tags=[
                    {"Key": "Application", "Value": "TailorBooking"},
                    {"Key": "RecipientRole", "Value": recipient_role},
                    {"Key": "DeliveryScope", "Value": "recipient_isolated"},
                ],
            )
            topic_arn = created.get("TopicArn", "")
        except (BotoCoreError, ClientError, Exception) as exc:
            if self._logger:
                self._logger.error(
                    "[SNS ERROR] create_topic failed role=%s error_type=%s",
                    recipient_role,
                    type(exc).__name__,
                )
            return {"status": "failed", "topic_arn": None, "topic_name": topic_name, "error": type(exc).__name__}

        if not topic_arn or (self.topic_arn and topic_arn == self.topic_arn):
            return {
                "status": "blocked_privacy_violation",
                "topic_arn": None,
                "topic_name": topic_name,
                "error": "isolated_topic_matches_shared_topic",
            }

        try:
            subs = self._list_topic_subscriptions(topic_arn)
        except (BotoCoreError, ClientError, Exception) as exc:
            if self._logger:
                self._logger.error(
                    "[SNS ERROR] list_subscriptions_by_topic failed role=%s error_type=%s",
                    recipient_role,
                    type(exc).__name__,
                )
            return {"status": "failed", "topic_arn": topic_arn, "topic_name": topic_name, "error": type(exc).__name__}

        active_subs = [s for s in subs if s.get("SubscriptionArn") != "Deleted"]
        other_subs = [
            s for s in active_subs
            if (s.get("Endpoint") or "").strip().lower() != recipient
            or (s.get("Protocol") or "").strip().lower() != "email"
        ]
        if other_subs:
            if self._logger:
                self._logger.error(
                    "[SNS PRIVACY BLOCK] Unexpected subscriber(s) detected on isolated topic role=%s",
                    recipient_role,
                )
            return {
                "status": "blocked_privacy_violation",
                "topic_arn": topic_arn,
                "topic_name": topic_name,
                "error": "unexpected_subscribers_present",
            }

        matching = [
            s for s in active_subs
            if (s.get("Endpoint") or "").strip().lower() == recipient
            and (s.get("Protocol") or "").strip().lower() == "email"
        ]
        if any(s.get("SubscriptionArn") not in {"", "PendingConfirmation", "Deleted", None} for s in matching):
            return {"status": "confirmed", "topic_arn": topic_arn, "topic_name": topic_name}
        if matching:
            return {"status": "pending_confirmation", "topic_arn": topic_arn, "topic_name": topic_name}

        try:
            client.subscribe(
                TopicArn=topic_arn,
                Protocol="email",
                Endpoint=recipient,
                ReturnSubscriptionArn=True,
            )
            if self._logger:
                self._logger.info(
                    "[SNS] Subscription confirmation requested role=%s topic=%s",
                    recipient_role,
                    topic_name,
                )
            return {"status": "pending_confirmation", "topic_arn": topic_arn, "topic_name": topic_name}
        except (BotoCoreError, ClientError, Exception) as exc:
            if self._logger:
                self._logger.error(
                    "[SNS ERROR] subscribe failed role=%s error_type=%s",
                    recipient_role,
                    type(exc).__name__,
                )
            return {"status": "failed", "topic_arn": topic_arn, "topic_name": topic_name, "error": type(exc).__name__}

    def _get_client(self) -> Any:
        if self._sns_client is None:
            # Uses the default credential chain (EC2 IAM instance role on AWS)
            self._sns_client = boto3.client(
                "sns",
                region_name=self.region_name,
                config=_SNS_BOTO_CONFIG,
            )
        return self._sns_client

    def _prune_dedupe_locked(self, now: float) -> None:
        expired = [k for k, ts in self._dedupe_cache.items() if now - ts > _DEDUPE_WINDOW_SECONDS]
        for k in expired:
            self._dedupe_cache.pop(k, None)

    def _is_duplicate(self, event_key: str) -> bool:
        now = time.monotonic()
        with self._lock:
            self._prune_dedupe_locked(now)
            return event_key in self._dedupe_cache

    def _mark_sent(self, event_key: str) -> None:
        now = time.monotonic()
        with self._lock:
            self._prune_dedupe_locked(now)
            self._dedupe_cache[event_key] = now
            self._dedupe_cache.move_to_end(event_key)
            while len(self._dedupe_cache) > _DEDUPE_MAX_ENTRIES:
                self._dedupe_cache.popitem(last=False)

    def _record_and_send(
        self,
        *,
        event_type: str,
        recipient_role: str,
        recipient_email: str,
        subject: str,
        message: str,
        html_body: str = "",
        order_id: str = "",
        recipient_id: str = "",
        event_key: str | None = None,
    ) -> dict[str, Any]:
        recipient = (recipient_email or "").strip().lower()
        safe_subject = _clean_subject(subject)
        timestamp = utc_now_iso()

        if not recipient:
            record: dict[str, Any] = {
                "order_id": order_id,
                "event_type": event_type,
                "recipient_role": recipient_role,
                "recipient": "",
                "subject": safe_subject,
                "message": message,
                "has_html": bool(html_body),
                "timestamp": timestamp,
                "channel": "none",
                "delivery_scope": "none",
                "status": "skipped_no_recipient",
            }
            if self._logger:
                self._logger.warning(
                    "[NOTIFICATION] Skipped event=%s role=%s order=%s: missing recipient email",
                    event_type,
                    recipient_role,
                    order_id or "-",
                )
            return record

        dedupe_key = event_key or f"{event_type}:{recipient_role}:{recipient}:{order_id}:{_short_hash(safe_subject)}:{_short_hash(message)}"
        if self._is_duplicate(dedupe_key):
            return {
                "order_id": order_id,
                "event_type": event_type,
                "recipient_role": recipient_role,
                "recipient": recipient,
                "subject": safe_subject,
                "timestamp": timestamp,
                "channel": "dedupe",
                "delivery_scope": "none",
                "status": "skipped_duplicate",
            }

        record = {
            "order_id": order_id,
            "event_type": event_type,
            "recipient_role": recipient_role,
            "recipient": recipient,
            "subject": safe_subject,
            "message": message,
            "has_html": bool(html_body),
            "timestamp": timestamp,
            "channel": "local_mock",
            "delivery_scope": "simulated",
            "status": "simulated",
        }

        use_isolated = self.recipient_isolation_enabled and recipient_role in {"customer", "tailor"}

        if not self.enabled or (not use_isolated and not self.topic_arn):
            self._mark_sent(dedupe_key)
            with self._lock:
                self.sent_log.append(record)
            if self._logger:
                self._logger.info(
                    "[SNS MOCK] event=%s role=%s order=%s recipient=%s",
                    event_type,
                    recipient_role,
                    order_id or "-",
                    recipient,
                )
            return record

        if use_isolated:
            sub = self.ensure_recipient_subscription(
                recipient_role=recipient_role,
                recipient_email=recipient,
                recipient_id=recipient_id,
            )
            sub_status = sub.get("status", "failed")
            record["channel"] = "aws_sns_isolated"
            record["delivery_scope"] = "recipient_isolated_email"
            if sub_status != "confirmed":
                record["status"] = sub_status
                if sub.get("error"):
                    record["error"] = sub["error"]
                with self._lock:
                    self.sent_log.append(record)
                return record

            target_topic_arn = str(sub["topic_arn"])
            # Omit raw recipient_email from SNS MessageAttributes on private single-owner topics
            attrs: dict[str, dict[str, str]] = {
                "event_type": {"DataType": "String", "StringValue": event_type},
                "recipient_role": {"DataType": "String", "StringValue": recipient_role},
            }
            if order_id:
                attrs["order_id"] = {"DataType": "String", "StringValue": order_id}
        else:
            target_topic_arn = str(self.topic_arn)
            record["channel"] = "aws_sns"
            record["delivery_scope"] = "topic_broadcast"
            attrs = {
                "event_type": {"DataType": "String", "StringValue": event_type},
                "recipient_role": {"DataType": "String", "StringValue": recipient_role},
                "recipient_email": {"DataType": "String", "StringValue": recipient},
            }
            if order_id:
                attrs["order_id"] = {"DataType": "String", "StringValue": order_id}

        try:
            response = self._get_client().publish(
                TopicArn=target_topic_arn,
                Subject=safe_subject,
                Message=message,
                MessageAttributes=attrs,
            )
            record["status"] = "sent"
            record["message_id"] = response.get("MessageId", "")
            self._mark_sent(dedupe_key)
            with self._lock:
                self.sent_log.append(record)
            if self._logger:
                self._logger.info(
                    "[SNS] Published event=%s role=%s scope=%s order=%s message_id=%s",
                    event_type,
                    recipient_role,
                    record["delivery_scope"],
                    order_id or "-",
                    record["message_id"],
                )
        except (BotoCoreError, ClientError, Exception) as exc:
            # Do NOT mark dedupe_key on failure so retries are not blocked.
            record["status"] = "failed"
            record["error"] = type(exc).__name__
            with self._lock:
                self.sent_log.append(record)
            if self._logger:
                self._logger.error(
                    "[SNS ERROR] Failed event=%s role=%s scope=%s order=%s error_type=%s",
                    event_type,
                    recipient_role,
                    record["delivery_scope"],
                    order_id or "-",
                    type(exc).__name__,
                )
        return record

    # ---------------- Message Formatting Helpers ----------------
    @staticmethod
    def _order_summary_block(order: dict[str, Any]) -> str:
        return (
            f"Order ID:         {order.get('order_id', 'N/A')}\n"
            f"Service Type:     {order.get('service_type', 'Custom Tailoring')}\n"
            f"Category:         {order.get('service_category', 'Stitching')}\n"
            f"Fabric:           {order.get('fabric_type', 'Customer Provided')} "
            f"({order.get('fabric_source', 'Customer own fabric')})\n"
            f"Appointment Date: {order.get('appointment_date', 'TBD')} "
            f"({order.get('appointment_slot', 'Standard Slot')})\n"
            f"Pickup Date:      {order.get('pickup_date', 'TBD')}\n"
            f"Delivery Date:    {order.get('delivery_date', 'TBD')}\n"
            f"Pickup Address:   {order.get('pickup_address', 'On file')}\n"
            f"Estimated Price:  INR {float(order.get('estimated_price', 0) or 0):,.2f}\n"
            f"Current Status:   {order.get('status', 'Pending')}\n"
            f"Progress:         {int(order.get('progress_percent', 0) or 0)}%"
        )

    def build_booking_message_parts(self, order: dict[str, Any]) -> tuple[str, str, str]:
        """Compose subject, plain-text body, and branded HTML body for a booking confirmation."""
        subject = f"TailorBooking Confirmation - Order {order['order_id']}"
        greeting = f"Hello {order.get('customer_name', 'Valued Customer')},"
        intro = (
            "Thank you for booking with TailorBooking. Your tailoring appointment "
            "has been registered successfully. You can track stitching progress anytime "
            "inside your customer dashboard."
        )
        rows = build_order_detail_rows(order, include_price=True, include_address=True)
        rows.append(("Updated At", utc_now_iso()))
        text_body = render_email_text(greeting=greeting, intro=intro, rows=rows)
        html_body = render_email_html(
            heading="Booking Confirmation",
            greeting=greeting,
            intro=intro,
            rows=rows,
        )
        return subject, text_body, html_body

    def build_booking_message(self, order: dict[str, Any]) -> tuple[str, str]:
        """Compose subject and plain-text body for a booking confirmation."""
        subject, text_body, _html_body = self.build_booking_message_parts(order)
        return subject, text_body

    # ---------------- Existing Public Entry Point ----------------
    def send_booking_confirmation(self, order: dict[str, Any]) -> dict[str, Any]:
        """Dispatch a booking confirmation through SNS or local simulated log."""
        subject, message, html_body = self.build_booking_message_parts(order)
        return self._record_and_send(
            event_type="BOOKING_CONFIRMED",
            recipient_role="customer",
            recipient_email=order.get("customer_email", ""),
            recipient_id=order.get("customer_id", ""),
            subject=subject,
            message=message,
            html_body=html_body,
            order_id=order.get("order_id", ""),
            event_key=f"BOOKING_CONFIRMED:customer:{order.get('order_id', '')}",
        )

    # ---------------- Customer, Tailor & Admin Automation ----------------
    def notify_customer_registered(self, customer: dict[str, Any]) -> list[dict[str, Any]]:
        now = utc_now_iso()
        cust_name = customer.get("full_name", "Valued Customer")
        cust_email = customer.get("email", "")
        cust_id = customer.get("customer_id", "")
        results = [
            self._record_and_send(
                event_type="CUSTOMER_REGISTERED",
                recipient_role="customer",
                recipient_email=cust_email,
                recipient_id=cust_id,
                subject="Welcome to TailorBooking",
                message=(
                    f"Hello {cust_name},\n\n"
                    "Your TailorBooking customer account has been created successfully.\n"
                    "You can now save your body measurements, schedule appointments, and track orders online.\n\n"
                    f"Account ID: {cust_id}\n"
                    f"Registered: {now}\n\n"
                    "Warm regards,\nThe TailorBooking Atelier Team"
                ),
                event_key=f"CUSTOMER_REGISTERED:customer:{cust_id}",
            )
        ]
        if self.admin_email:
            results.append(
                self._record_and_send(
                    event_type="ADMIN_NEW_CUSTOMER",
                    recipient_role="admin",
                    recipient_email=self.admin_email,
                    subject=f"New Customer Registered - {cust_name}",
                    message=(
                        "Hello Administrator,\n\n"
                        "A new customer has registered on TailorBooking.\n\n"
                        f"Customer ID: {cust_id}\n"
                        f"Name:        {cust_name}\n"
                        f"Email:       {cust_email}\n"
                        f"Phone:       {customer.get('phone', 'Not provided')}\n"
                        f"City:        {customer.get('city', 'Not provided')}\n"
                        f"Timestamp:   {now}\n"
                    ),
                    event_key=f"ADMIN_NEW_CUSTOMER:admin:{cust_id}",
                )
            )
        return results

    def notify_tailor_registered(self, tailor: dict[str, Any]) -> list[dict[str, Any]]:
        if not self.admin_email:
            return []
        now = utc_now_iso()
        tid = tailor.get("tailor_id", "")
        name = tailor.get("full_name", "Tailor Applicant")
        return [
            self._record_and_send(
                event_type="ADMIN_NEW_TAILOR_APPLICATION",
                recipient_role="admin",
                recipient_email=self.admin_email,
                subject=f"New Tailor Application - {name}",
                message=(
                    "Hello Administrator,\n\n"
                    "A new tailor has applied to join TailorBooking and awaits review.\n\n"
                    f"Tailor ID:  {tid}\n"
                    f"Name:       {name}\n"
                    f"Email:      {tailor.get('email', '')}\n"
                    f"Specialty:  {tailor.get('specialty', '')}\n"
                    f"Experience: {tailor.get('experience_years', 0)} years\n"
                    f"Timestamp:  {now}\n"
                ),
                event_key=f"ADMIN_NEW_TAILOR_APPLICATION:admin:{tid}",
            )
        ]

    def notify_tailor_decision(self, tailor: dict[str, Any], decision: str) -> list[dict[str, Any]]:
        now = utc_now_iso()
        tid = tailor.get("tailor_id", "")
        approved = decision == "approve"
        event_type = "TAILOR_APPROVED" if approved else "TAILOR_REJECTED"
        subject = (
            "Your TailorBooking Application Was Approved"
            if approved
            else "Update on Your TailorBooking Application"
        )
        body_line = (
            "Your tailor profile has been approved. You can now sign in to the Tailor Workbench to view assigned orders."
            if approved
            else "Your tailor application could not be approved at this time. Please contact the administrator for more details."
        )
        return [
            self._record_and_send(
                event_type=event_type,
                recipient_role="tailor",
                recipient_email=tailor.get("email", ""),
                recipient_id=tid,
                subject=subject,
                message=(
                    f"Hello {tailor.get('full_name', 'Tailor')},\n\n"
                    f"{body_line}\n\n"
                    f"Tailor ID:  {tid}\n"
                    f"Specialty:  {tailor.get('specialty', '')}\n"
                    f"Updated At: {now}\n\n"
                    "Warm regards,\nThe TailorBooking Atelier Team"
                ),
                event_key=f"{event_type}:tailor:{tid}:{now[:16]}",
            )
        ]

    def notify_booking_created(self, order: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """Notify customer (booking confirmation) and admin (new booking/order)."""
        customer_notif = self.send_booking_confirmation(order)
        extras: list[dict[str, Any]] = []
        if self.admin_email:
            extras.append(
                self._record_and_send(
                    event_type="ADMIN_NEW_BOOKING",
                    recipient_role="admin",
                    recipient_email=self.admin_email,
                    subject=f"New Booking - Order {order.get('order_id', '')}",
                    message=(
                        "Hello Administrator,\n\n"
                        f"A new tailoring booking has been placed by {order.get('customer_name', 'a customer')}.\n\n"
                        f"{self._order_summary_block(order)}\n"
                        f"Customer Email:   {order.get('customer_email', '')}\n"
                        f"Created At:       {order.get('created_at', utc_now_iso())}\n"
                    ),
                    order_id=order.get("order_id", ""),
                    event_key=f"ADMIN_NEW_BOOKING:admin:{order.get('order_id', '')}",
                )
            )
        return customer_notif, extras

    def notify_order_assigned(
        self,
        order: dict[str, Any],
        tailor: dict[str, Any],
        *,
        prev_tailor: dict[str, Any] | None = None,
        actor: str = "Administrator",
        notify_customer: bool = False,
    ) -> list[dict[str, Any]]:
        now = utc_now_iso()
        oid = order.get("order_id", "")
        results: list[dict[str, Any]] = []

        results.append(
            self._record_and_send(
                event_type="TAILOR_ORDER_ASSIGNED",
                recipient_role="tailor",
                recipient_email=tailor.get("email", ""),
                recipient_id=tailor.get("tailor_id", ""),
                subject=f"New Order Assigned - {oid}",
                message=(
                    f"Hello {tailor.get('full_name', 'Tailor')},\n\n"
                    f"Order {oid} has been assigned to you by {actor}.\n\n"
                    f"Customer Name:    {order.get('customer_name', '')}\n"
                    f"{self._order_summary_block(order)}\n"
                    f"Updated At:       {now}\n\n"
                    "Open your Tailor Workbench to review customer measurements and garment details.\n"
                ),
                order_id=oid,
                event_key=f"TAILOR_ORDER_ASSIGNED:tailor:{oid}:{tailor.get('tailor_id', '')}:{order.get('updated_at', now)}",
            )
        )

        is_reassignment = bool(
            prev_tailor and prev_tailor.get("tailor_id") != tailor.get("tailor_id")
        )
        if is_reassignment and prev_tailor and prev_tailor.get("email"):
            results.append(
                self._record_and_send(
                    event_type="TAILOR_ORDER_REASSIGNED",
                    recipient_role="tailor",
                    recipient_email=prev_tailor.get("email", ""),
                    recipient_id=prev_tailor.get("tailor_id", ""),
                    subject=f"Order Reassigned - {oid}",
                    message=(
                        f"Hello {prev_tailor.get('full_name', 'Tailor')},\n\n"
                        f"Order {oid} ({order.get('service_type', '')}) has been reassigned to another tailor by {actor}.\n"
                        f"Updated At: {now}\n"
                    ),
                    order_id=oid,
                    event_key=f"TAILOR_ORDER_REASSIGNED:tailor:{oid}:{prev_tailor.get('tailor_id', '')}:{order.get('updated_at', now)}",
                )
            )

        if notify_customer and order.get("customer_email"):
            cust_event = "ORDER_REASSIGNED" if is_reassignment else "ORDER_ASSIGNED"
            cust_subject = (
                f"Tailor Reassigned - Order {oid}"
                if is_reassignment
                else f"Tailor Assigned - Order {oid}"
            )
            cust_intro = (
                f"Your order {oid} has been reassigned to {tailor.get('full_name', 'a tailor')}."
                if is_reassignment
                else f"Your order {oid} has been assigned to {tailor.get('full_name', 'a tailor')}."
            )
            results.append(
                self._record_and_send(
                    event_type=cust_event,
                    recipient_role="customer",
                    recipient_email=order.get("customer_email", ""),
                    recipient_id=order.get("customer_id", ""),
                    subject=cust_subject,
                    message=(
                        f"Hello {order.get('customer_name', 'Valued Customer')},\n\n"
                        f"{cust_intro}\n\n"
                        f"Updated By:       {actor}\n"
                        f"Updated At:       {now}\n\n"
                        f"{self._order_summary_block(order)}\n\n"
                        "Warm regards,\nThe TailorBooking Atelier Team"
                    ),
                    order_id=oid,
                    event_key=f"{cust_event}:customer:{oid}:{tailor.get('tailor_id', '')}:{order.get('updated_at', now)}",
                )
            )
        return results

    def notify_order_unassigned(
        self,
        order: dict[str, Any],
        prev_tailor: dict[str, Any],
        *,
        actor: str = "Administrator",
    ) -> list[dict[str, Any]]:
        if not prev_tailor or not prev_tailor.get("email"):
            return []
        now = utc_now_iso()
        oid = order.get("order_id", "")
        return [
            self._record_and_send(
                event_type="TAILOR_ORDER_UNASSIGNED",
                recipient_role="tailor",
                recipient_email=prev_tailor.get("email", ""),
                recipient_id=prev_tailor.get("tailor_id", ""),
                subject=f"Order Unassigned - {oid}",
                message=(
                    f"Hello {prev_tailor.get('full_name', 'Tailor')},\n\n"
                    f"Order {oid} ({order.get('service_type', '')}) has been unassigned from you by {actor}.\n"
                    f"Current Status: {order.get('status', 'Pending')}\n"
                    f"Updated At: {now}\n"
                ),
                order_id=oid,
                event_key=f"TAILOR_ORDER_UNASSIGNED:tailor:{oid}:{prev_tailor.get('tailor_id', '')}:{order.get('updated_at', now)}",
            )
        ]

    def notify_order_status_changed(
        self,
        order: dict[str, Any],
        *,
        prev_status: str,
        new_status: str,
        actor: str,
        note: str = "",
        tailor: dict[str, Any] | None = None,
        schedule_changes: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        now = utc_now_iso()
        oid = order.get("order_id", "")
        if prev_status == new_status:
            event_type, friendly_title = ("ORDER_PROGRESS_UPDATED", "Order Progress Updated")
        else:
            event_type, friendly_title = STATUS_EVENT_MAP.get(
                new_status, ("ORDER_STATUS_UPDATED", f"Status Updated: {new_status}")
            )
        results: list[dict[str, Any]] = []
        note_line = f"Note:             {note}\n" if note else ""
        schedule_block = ""
        if schedule_changes:
            schedule_block = "Schedule Updates:\n" + "\n".join(f"- {item}" for item in schedule_changes) + "\n"

        note_hash = _short_hash(note)
        sched_hash = _short_hash("|".join(schedule_changes or []))
        progress_key = f"{order.get('progress_percent', 0)}:{note_hash}:{sched_hash}"
        event_suffix = (
            f"{prev_status}->{new_status}:{progress_key}"
            if prev_status == new_status
            else f"{prev_status}->{new_status}:{note_hash}:{sched_hash}"
        )

        # Customer notification for every status or progress update
        results.append(
            self._record_and_send(
                event_type=event_type,
                recipient_role="customer",
                recipient_email=order.get("customer_email", ""),
                recipient_id=order.get("customer_id", ""),
                subject=f"{friendly_title} - Order {oid}",
                message=(
                    f"Hello {order.get('customer_name', 'Valued Customer')},\n\n"
                    f"Your order {oid} has been updated.\n\n"
                    f"Previous Status:  {prev_status or 'N/A'}\n"
                    f"New Status:       {new_status}\n"
                    f"Updated By:       {actor}\n"
                    f"Updated At:       {now}\n"
                    f"{note_line}{schedule_block}\n"
                    f"{self._order_summary_block(order)}\n\n"
                    "Warm regards,\nThe TailorBooking Atelier Team"
                ),
                order_id=oid,
                event_key=f"{event_type}:customer:{oid}:{event_suffix}:{order.get('updated_at', now)}",
            )
        )

        # Admin notification on cancellations, status transitions, and progress updates
        if self.admin_email:
            if new_status == "Cancelled" and prev_status != "Cancelled":
                admin_event = "ADMIN_ORDER_CANCELLED"
            elif prev_status == new_status:
                admin_event = "ADMIN_ORDER_PROGRESS_UPDATED"
            else:
                admin_event = "ADMIN_ORDER_STATUS_CHANGED"
            results.append(
                self._record_and_send(
                    event_type=admin_event,
                    recipient_role="admin",
                    recipient_email=self.admin_email,
                    subject=f"Order {oid} - {friendly_title if prev_status == new_status else new_status}",
                    message=(
                        "Hello Administrator,\n\n"
                        f"Order {oid} ({order.get('customer_name', '')}) changed from '{prev_status}' to '{new_status}'.\n"
                        f"Updated By: {actor}\n"
                        f"Updated At: {now}\n"
                        f"{note_line}{schedule_block}\n"
                        f"{self._order_summary_block(order)}\n"
                    ),
                    order_id=oid,
                    event_key=f"{admin_event}:admin:{oid}:{event_suffix}:{order.get('updated_at', now)}",
                )
            )

        # Notify assigned tailor if cancelled or updated by someone else (customer/admin)
        if tailor and tailor.get("email") and actor != tailor.get("full_name"):
            if new_status == "Cancelled" or new_status in {"Confirmed", "Ready for Delivery", "Completed"}:
                t_event = "TAILOR_ORDER_CANCELLED" if new_status == "Cancelled" else "TAILOR_ORDER_UPDATED"
                results.append(
                    self._record_and_send(
                        event_type=t_event,
                        recipient_role="tailor",
                        recipient_email=tailor.get("email", ""),
                        recipient_id=tailor.get("tailor_id", ""),
                        subject=f"Order {oid} - {new_status}",
                        message=(
                            f"Hello {tailor.get('full_name', 'Tailor')},\n\n"
                            f"Order {oid} status changed from '{prev_status}' to '{new_status}' by {actor}.\n"
                            f"Updated At: {now}\n"
                            f"{note_line}\n"
                            f"{self._order_summary_block(order)}\n"
                        ),
                        order_id=oid,
                        event_key=f"{t_event}:tailor:{oid}:{prev_status}->{new_status}:{order.get('updated_at', now)}",
                    )
                )
        return results

    def notify_booking_updated(
        self,
        order: dict[str, Any],
        *,
        changes: list[str],
        actor: str,
        tailor: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        if not changes:
            return []
        now = utc_now_iso()
        oid = order.get("order_id", "")
        change_text = "\n".join(f"- {item}" for item in changes)
        change_hash = _short_hash("|".join(changes))
        results = [
            self._record_and_send(
                event_type="ORDER_DETAILS_UPDATED",
                recipient_role="customer",
                recipient_email=order.get("customer_email", ""),
                recipient_id=order.get("customer_id", ""),
                subject=f"Booking Updated - Order {oid}",
                message=(
                    f"Hello {order.get('customer_name', 'Valued Customer')},\n\n"
                    f"Details for your order {oid} have been updated by {actor}:\n\n"
                    f"{change_text}\n\n"
                    f"{self._order_summary_block(order)}\n"
                    f"Updated At:       {now}\n\n"
                    "Warm regards,\nThe TailorBooking Atelier Team"
                ),
                order_id=oid,
                event_key=f"ORDER_DETAILS_UPDATED:customer:{oid}:{order.get('updated_at', now)}:{change_hash}",
            )
        ]
        if tailor and tailor.get("email") and tailor.get("full_name") != actor:
            results.append(
                self._record_and_send(
                    event_type="TAILOR_BOOKING_UPDATED",
                    recipient_role="tailor",
                    recipient_email=tailor.get("email", ""),
                    recipient_id=tailor.get("tailor_id", ""),
                    subject=f"Order Details Updated - {oid}",
                    message=(
                        f"Hello {tailor.get('full_name', 'Tailor')},\n\n"
                        f"Order {oid} ({order.get('customer_name', '')}) was updated by {actor}:\n\n"
                        f"{change_text}\n\n"
                        f"{self._order_summary_block(order)}\n"
                        f"Updated At:       {now}\n"
                    ),
                    order_id=oid,
                    event_key=f"TAILOR_BOOKING_UPDATED:tailor:{oid}:{order.get('updated_at', now)}:{change_hash}",
                )
            )
        if self.admin_email:
            results.append(
                self._record_and_send(
                    event_type="ADMIN_BOOKING_UPDATED",
                    recipient_role="admin",
                    recipient_email=self.admin_email,
                    subject=f"Order Updated - {oid}",
                    message=(
                        "Hello Administrator,\n\n"
                        f"Order {oid} ({order.get('customer_name', '')}) was updated by {actor}:\n\n"
                        f"{change_text}\n\n"
                        f"Updated At: {now}\n"
                    ),
                    order_id=oid,
                    event_key=f"ADMIN_BOOKING_UPDATED:admin:{oid}:{order.get('updated_at', now)}:{change_hash}",
                )
            )
        return results

    def notify_measurements_updated(
        self,
        customer: dict[str, Any],
        *,
        active_orders: list[dict[str, Any]],
        tailors_by_id: dict[str, dict[str, Any]],
    ) -> list[dict[str, Any]]:
        now = utc_now_iso()
        cid = customer.get("customer_id", "")
        cname = customer.get("full_name", "Valued Customer")
        unit = customer.get("measurement_unit", "inches")
        results = [
            self._record_and_send(
                event_type="MEASUREMENTS_UPDATED",
                recipient_role="customer",
                recipient_email=customer.get("email", ""),
                recipient_id=cid,
                subject="Your Body Measurements Were Updated",
                message=(
                    f"Hello {cname},\n\n"
                    f"Your saved body measurement profile ({unit}) was updated successfully.\n"
                    "New bookings will automatically attach these updated measurements.\n\n"
                    f"Updated At: {now}\n\n"
                    "Warm regards,\nThe TailorBooking Atelier Team"
                ),
                event_key=f"MEASUREMENTS_UPDATED:customer:{cid}:{customer.get('updated_at', now)}",
            )
        ]
        notified_tailors: set[str] = set()
        for order in active_orders:
            tid = order.get("tailor_id", "")
            if not tid or tid in notified_tailors:
                continue
            tailor = tailors_by_id.get(tid)
            if not tailor or not tailor.get("email"):
                continue
            notified_tailors.add(tid)
            results.append(
                self._record_and_send(
                    event_type="TAILOR_MEASUREMENTS_UPDATED",
                    recipient_role="tailor",
                    recipient_email=tailor["email"],
                    recipient_id=tid,
                    subject=f"Customer Measurements Updated - Order {order.get('order_id', '')}",
                    message=(
                        f"Hello {tailor.get('full_name', 'Tailor')},\n\n"
                        f"Customer {cname} updated their body measurement profile ({unit}).\n"
                        f"Please verify before cutting or fitting for active order {order.get('order_id', '')}.\n\n"
                        f"Updated At: {now}\n"
                    ),
                    order_id=order.get("order_id", ""),
                    event_key=f"TAILOR_MEASUREMENTS_UPDATED:tailor:{tid}:{cid}:{customer.get('updated_at', now)}",
                )
            )
        return results

    def notify_feedback_submitted(self, feedback: dict[str, Any]) -> list[dict[str, Any]]:
        if not self.admin_email:
            return []
        oid = feedback.get("order_id", "")
        return [
            self._record_and_send(
                event_type="ADMIN_NEW_FEEDBACK",
                recipient_role="admin",
                recipient_email=self.admin_email,
                subject=f"New Feedback Submitted - Order {oid}",
                message=(
                    "Hello Administrator,\n\n"
                    f"Customer {feedback.get('customer_name', '')} submitted a {feedback.get('rating', 0)}/5 rating for order {oid}.\n\n"
                    f"Comment: {feedback.get('comments', '')}\n"
                    f"Submitted At: {feedback.get('created_at', utc_now_iso())}\n"
                ),
                order_id=oid,
                event_key=f"ADMIN_NEW_FEEDBACK:admin:{feedback.get('feedback_id', '')}",
            )
        ]

    def notify_feedback_response(
        self, feedback: dict[str, Any], customer_email: str
    ) -> list[dict[str, Any]]:
        if not customer_email:
            return []
        oid = feedback.get("order_id", "")
        return [
            self._record_and_send(
                event_type="FEEDBACK_RESPONSE",
                recipient_role="customer",
                recipient_email=customer_email,
                subject=f"Studio Response to Your Feedback - Order {oid}",
                message=(
                    f"Hello {feedback.get('customer_name', 'Valued Customer')},\n\n"
                    f"Our team responded to your feedback for order {oid}:\n\n"
                    f"{feedback.get('admin_response', '')}\n\n"
                    f"Updated At: {utc_now_iso()}\n\n"
                    "Warm regards,\nThe TailorBooking Atelier Team"
                ),
                order_id=oid,
                event_key=f"FEEDBACK_RESPONSE:customer:{feedback.get('feedback_id', '')}:{_short_hash(feedback.get('admin_response', ''))}",
            )
        ]

    def notify_escalation_submitted(self, escalation: dict[str, Any]) -> list[dict[str, Any]]:
        if not self.admin_email:
            return []
        eid = escalation.get("escalation_id", "")
        return [
            self._record_and_send(
                event_type="ADMIN_NEW_ESCALATION",
                recipient_role="admin",
                recipient_email=self.admin_email,
                subject=f"New Complaint [{escalation.get('priority', 'Medium')}] - {eid}",
                message=(
                    "Hello Administrator,\n\n"
                    f"A new customer complaint has been logged by {escalation.get('customer_name', '')}.\n\n"
                    f"Ticket ID: {eid}\n"
                    f"Order ID:  {escalation.get('order_id', 'GENERAL')}\n"
                    f"Category:  {escalation.get('category', '')}\n"
                    f"Priority:  {escalation.get('priority', '')}\n"
                    f"Subject:   {escalation.get('subject', '')}\n"
                    f"Details:   {escalation.get('description', '')}\n"
                    f"Logged At: {escalation.get('created_at', utc_now_iso())}\n"
                ),
                order_id=escalation.get("order_id", ""),
                event_key=f"ADMIN_NEW_ESCALATION:admin:{eid}",
            )
        ]

    def notify_escalation_updated(
        self, escalation: dict[str, Any], customer_email: str
    ) -> list[dict[str, Any]]:
        if not customer_email:
            return []
        eid = escalation.get("escalation_id", "")
        note_line = f"Resolution Note: {escalation.get('admin_notes')}\n" if escalation.get("admin_notes") else ""
        return [
            self._record_and_send(
                event_type="ESCALATION_UPDATED",
                recipient_role="customer",
                recipient_email=customer_email,
                subject=f"Update on Support Ticket {eid}",
                message=(
                    f"Hello {escalation.get('customer_name', 'Valued Customer')},\n\n"
                    f"Your support ticket {eid} ({escalation.get('subject', '')}) has been updated.\n\n"
                    f"Status:   {escalation.get('status', '')}\n"
                    f"Priority: {escalation.get('priority', '')}\n"
                    f"{note_line}"
                    f"Updated At: {utc_now_iso()}\n\n"
                    "Warm regards,\nThe TailorBooking Atelier Team"
                ),
                order_id=escalation.get("order_id", ""),
                event_key=f"ESCALATION_UPDATED:customer:{eid}:{escalation.get('status', '')}:{escalation.get('priority', '')}:{_short_hash(escalation.get('admin_notes', ''))}",
            )
        ]

    def notify_system_error(self, context: str, error_summary: str) -> dict[str, Any] | None:
        if not self.admin_email:
            return None
        safe_context = _clean_subject(str(context or "application_error"))[:60]
        safe_summary = _WHITESPACE_RE.sub(" ", str(error_summary or "")).strip()[:240]
        return self._record_and_send(
            event_type="ADMIN_SYSTEM_ERROR",
            recipient_role="admin",
            recipient_email=self.admin_email,
            subject=f"TailorBooking Alert - {safe_context}",
            message=(
                "Hello Administrator,\n\n"
                "An application error occurred on TailorBooking.\n\n"
                f"Context:   {safe_context}\n"
                f"Summary:   {safe_summary}\n"
                f"Timestamp: {utc_now_iso()}\n"
            ),
            event_key=f"ADMIN_SYSTEM_ERROR:{_short_hash(safe_context)}:{_short_hash(safe_summary)}",
        )


def init_notification_service(app: Flask) -> NotificationService:
    service = NotificationService(
        enabled=bool(app.config.get("SNS_ENABLED", False)),
        topic_arn=app.config.get("SNS_TOPIC_ARN"),
        region_name=app.config.get("AWS_REGION", "ap-south-1"),
        admin_email=str(app.config.get("ADMIN_EMAIL", "")),
        confirmations_topic_name=str(
            app.config.get("SNS_CONFIRMATIONS_TOPIC_NAME", "TailorBookingConfirmations")
        ),
        recipient_isolation_enabled=bool(
            app.config.get("SNS_RECIPIENT_ISOLATION_ENABLED", False)
        ),
        recipient_topic_prefix=str(
            app.config.get("SNS_RECIPIENT_TOPIC_PREFIX", "TailorBooking_")
        ),
        logger=app.logger,
    )
    app.extensions["notifications"] = service
    return service


def get_notification_service() -> NotificationService:
    return current_app.extensions["notifications"]
