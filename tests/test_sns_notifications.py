"""Tests for TailorBookingConfirmations & recipient-isolated SNS email notifications."""

from __future__ import annotations

from datetime import date, timedelta
from unittest.mock import MagicMock

import pytest
from botocore.exceptions import ClientError

from app import create_app
from models.constants import ROLE_ADMIN, ROLE_CUSTOMER
from services.email_templates import (
    build_order_detail_rows,
    render_email_html,
    render_email_text,
)
from services.notification_service import NotificationService

ADMIN_ARN = "arn:aws:sns:ap-south-1:123456789012:TailorBookingConfirmations"


class FakeSNSClient:
    """In-memory SNS mock supporting create_topic, list_subscriptions_by_topic, subscribe, publish."""

    def __init__(self, *, preconfirmed: dict[str, str] | None = None) -> None:
        self.topics: dict[str, str] = {}
        self.subs: dict[str, list[dict[str, str]]] = {}
        self.published: list[dict] = []
        self.subscribe_calls: list[dict] = []
        self._preconfirmed = {k.lower(): v for k, v in (preconfirmed or {}).items()}
        self._seq = 0

    def create_topic(self, Name: str, Tags: list | None = None) -> dict:
        if Name not in self.topics:
            self.topics[Name] = f"arn:aws:sns:ap-south-1:123456789012:{Name}"
            self.subs[self.topics[Name]] = []
            # Allow test setup to pre-confirm specific endpoints on matching topic names
            for email, arn_name in list(self._preconfirmed.items()):
                if arn_name == Name:
                    self.subs[self.topics[Name]].append(
                        {
                            "Protocol": "email",
                            "Endpoint": email,
                            "SubscriptionArn": f"{self.topics[Name]}:sub-{email}",
                        }
                    )
        return {"TopicArn": self.topics[Name]}

    def list_subscriptions_by_topic(self, TopicArn: str, NextToken: str | None = None) -> dict:
        return {"Subscriptions": list(self.subs.get(TopicArn, []))}

    def subscribe(
        self,
        TopicArn: str,
        Protocol: str,
        Endpoint: str,
        ReturnSubscriptionArn: bool = False,
    ) -> dict:
        self.subscribe_calls.append(
            {"TopicArn": TopicArn, "Protocol": Protocol, "Endpoint": Endpoint}
        )
        self.subs.setdefault(TopicArn, []).append(
            {
                "Protocol": Protocol,
                "Endpoint": Endpoint,
                "SubscriptionArn": "PendingConfirmation",
            }
        )
        return {"SubscriptionArn": "PendingConfirmation"}

    def publish(self, **kwargs) -> dict:
        self._seq += 1
        self.published.append(kwargs)
        return {"MessageId": f"msg-{self._seq}"}


def _make_isolated_service(fake_sns: FakeSNSClient) -> NotificationService:
    return NotificationService(
        enabled=True,
        topic_arn=ADMIN_ARN,
        region_name="ap-south-1",
        admin_email="admin@tailorbooking.local",
        confirmations_topic_name="TailorBookingConfirmations",
        recipient_isolation_enabled=True,
        recipient_topic_prefix="TailorBooking_",
        sns_client=fake_sns,
    )


def test_booking_email_uses_isolated_topic_with_full_details():
    fake = FakeSNSClient()
    svc = _make_isolated_service(fake)
    cust_topic = svc.build_recipient_topic_name("customer", "alice@example.com", "CUST-A")
    # Confirm PII email is NOT embedded in AWS topic name
    assert "alice" not in cust_topic
    assert "@" not in cust_topic
    fake._preconfirmed["alice@example.com"] = cust_topic

    order = {
        "order_id": "TB-2026-5001",
        "customer_id": "CUST-A",
        "customer_name": "Alice",
        "customer_email": "alice@example.com",
        "service_type": "Bespoke Two-Piece Suit",
        "service_category": "Stitching",
        "appointment_date": "2026-12-28",
        "appointment_slot": "11:00 AM - 01:00 PM",
        "pickup_date": "2026-12-29",
        "delivery_date": "2027-01-06",
        "pickup_address": "10 Main St",
        "fabric_type": "Wool",
        "fabric_source": "Shop fabric",
        "estimated_price": 4500,
        "status": "Pending",
        "progress_percent": 10,
    }
    cust_res, admin_res = svc.notify_booking_created(order)

    assert cust_res["status"] == "sent"
    assert cust_res["channel"] == "aws_sns_isolated"
    assert cust_res["delivery_scope"] == "recipient_isolated_email"
    assert admin_res[0]["status"] == "sent"
    assert admin_res[0]["delivery_scope"] == "topic_broadcast"

    # Customer message went ONLY to Alice's isolated topic (never shared admin topic)
    cust_pub = [p for p in fake.published if p["MessageAttributes"]["recipient_role"]["StringValue"] == "customer"]
    admin_pub = [p for p in fake.published if p["MessageAttributes"]["recipient_role"]["StringValue"] == "admin"]
    assert len(cust_pub) == 1
    assert len(admin_pub) == 1
    assert cust_pub[0]["TopicArn"].endswith(cust_topic)
    assert cust_pub[0]["TopicArn"] != ADMIN_ARN
    assert admin_pub[0]["TopicArn"] == ADMIN_ARN
    # Raw email omitted from MessageAttributes on private single-owner topic
    assert "recipient_email" not in cust_pub[0]["MessageAttributes"]

    msg = cust_pub[0]["Message"]
    for token in ("TB-2026-5001", "Bespoke Two-Piece Suit", "2026-12-28", "11:00 AM - 01:00 PM"):
        assert token in msg


def test_subscription_confirmation_flow_prevents_premature_send():
    fake = FakeSNSClient()
    svc = _make_isolated_service(fake)
    order = {
        "order_id": "TB-2026-SUB-1",
        "customer_id": "CUST-S",
        "customer_name": "Sam",
        "customer_email": "sam@example.com",
        "service_type": "Custom Dress Shirt",
        "appointment_date": "2026-12-30",
        "appointment_slot": "09:00 AM - 11:00 AM",
    }

    # First attempt requests subscription confirmation and does NOT publish
    first = svc.send_booking_confirmation(order)
    assert first["status"] == "pending_confirmation"
    assert len(fake.subscribe_calls) == 1
    assert len(fake.published) == 0

    # Second attempt while still pending does NOT send duplicate subscribe requests
    second = svc.send_booking_confirmation(order)
    assert second["status"] == "pending_confirmation"
    assert len(fake.subscribe_calls) == 1
    assert len(fake.published) == 0

    # Once user clicks confirmation link, retry succeeds (not blocked by dedupe)
    topic_name = svc.build_recipient_topic_name("customer", "sam@example.com", "CUST-S")
    topic_arn = fake.topics[topic_name]
    fake.subs[topic_arn][0]["SubscriptionArn"] = f"{topic_arn}:confirmed-1"

    third = svc.send_booking_confirmation(order)
    assert third["status"] == "sent"
    assert len(fake.published) == 1

    # Repeating after successful send IS deduplicated
    fourth = svc.send_booking_confirmation(order)
    assert fourth["status"] == "skipped_duplicate"
    assert len(fake.published) == 1


def test_cross_customer_privacy_isolation_fails_closed():
    fake = FakeSNSClient()
    svc = _make_isolated_service(fake)
    topic_a = svc.build_recipient_topic_name("customer", "a@example.com", "CUST-A")
    topic_b = svc.build_recipient_topic_name("customer", "b@example.com", "CUST-B")
    assert topic_a != topic_b

    # Simulate misconfiguration: unexpected second subscriber added to Customer A's topic
    arn_a = fake.create_topic(Name=topic_a)["TopicArn"]
    fake.subs[arn_a] = [
        {"Protocol": "email", "Endpoint": "a@example.com", "SubscriptionArn": f"{arn_a}:1"},
        {"Protocol": "email", "Endpoint": "b@example.com", "SubscriptionArn": f"{arn_a}:2"},
    ]
    res = svc.send_booking_confirmation(
        {
            "order_id": "TB-PRIV-1",
            "customer_id": "CUST-A",
            "customer_name": "A",
            "customer_email": "a@example.com",
            "service_type": "Suit",
        }
    )
    assert res["status"] == "blocked_privacy_violation"
    assert len(fake.published) == 0

    # Simulate misconfiguration: create_topic returns shared admin topic ARN
    bad_client = MagicMock()
    bad_client.create_topic.return_value = {"TopicArn": ADMIN_ARN}
    svc_bad = NotificationService(
        enabled=True,
        topic_arn=ADMIN_ARN,
        admin_email="admin@tailorbooking.local",
        recipient_isolation_enabled=True,
        sns_client=bad_client,
    )
    blocked = svc_bad.send_booking_confirmation(
        {
            "order_id": "TB-PRIV-2",
            "customer_id": "CUST-A",
            "customer_name": "A",
            "customer_email": "a@example.com",
            "service_type": "Suit",
        }
    )
    assert blocked["status"] == "blocked_privacy_violation"
    bad_client.publish.assert_not_called()


def test_tailor_assignment_reassignment_unassignment_and_cancel_isolation():
    fake = FakeSNSClient()
    svc = _make_isolated_service(fake)
    t1 = {"tailor_id": "TLR-1", "full_name": "Vikram", "email": "vikram@example.com"}
    t2 = {"tailor_id": "TLR-2", "full_name": "Meera", "email": "meera@example.com"}
    t1_topic = svc.build_recipient_topic_name("tailor", t1["email"], t1["tailor_id"])
    t2_topic = svc.build_recipient_topic_name("tailor", t2["email"], t2["tailor_id"])
    c_topic = svc.build_recipient_topic_name("customer", "cust@example.com", "CUST-1")
    fake._preconfirmed[t1["email"]] = t1_topic
    fake._preconfirmed[t2["email"]] = t2_topic
    fake._preconfirmed["cust@example.com"] = c_topic

    order = {
        "order_id": "TB-TLR-1",
        "customer_id": "CUST-1",
        "customer_name": "Customer One",
        "customer_email": "cust@example.com",
        "service_type": "Tailored Trousers",
        "appointment_date": "2026-12-29",
        "appointment_slot": "02:00 PM - 04:00 PM",
        "status": "Assigned",
        "updated_at": "2026-12-23T10:00:00+00:00",
    }

    # Assign to t1 only -> t2 receives nothing
    svc.notify_order_assigned(order, t1, notify_customer=False)
    assert len(fake.published) == 1
    assert fake.published[0]["TopicArn"].endswith(t1_topic)

    # Reassign t1 -> t2 (same status) -> t1, t2, and customer each get isolated publish
    fake.published.clear()
    order_re = {**order, "updated_at": "2026-12-23T10:05:00+00:00"}
    svc.notify_order_assigned(order_re, t2, prev_tailor=t1, notify_customer=True)
    target_arns = {p["TopicArn"].split(":")[-1] for p in fake.published}
    assert target_arns == {t1_topic, t2_topic, c_topic}

    # Cancel -> customer, admin (shared topic), and affected tailor (t2) notified; t1 untouched
    fake.published.clear()
    order_cancel = {**order_re, "status": "Cancelled", "updated_at": "2026-12-23T10:10:00+00:00"}
    svc.notify_order_status_changed(
        order_cancel,
        prev_status="Assigned",
        new_status="Cancelled",
        actor="Customer One",
        note="Plans changed",
        tailor=t2,
    )
    cancel_topics = {p["TopicArn"].split(":")[-1] for p in fake.published}
    assert cancel_topics == {c_topic, "TailorBookingConfirmations", t2_topic}


def test_failed_booking_does_not_send_notification_and_sns_failure_preserves_booking():
    app = create_app(
        "testing",
        config_overrides={
            "WTF_CSRF_ENABLED": False,
            "ENABLE_SEED_DATA": True,
            "ADMIN_EMAIL": "admin@tailorbooking.local",
            "SEED_ADMIN_PASSWORD": "AdminTest123",
            "SEED_TAILOR_PASSWORD": "TailorTest123",
            "SEED_CUSTOMER_PASSWORD": "CustomerTest123",
        },
    )
    failing_sns = MagicMock()
    failing_sns.create_topic.side_effect = ClientError(
        {"Error": {"Code": "InternalError", "Message": "SNS outage"}}, "CreateTopic"
    )
    failing_sns.publish.side_effect = ClientError(
        {"Error": {"Code": "InternalError", "Message": "SNS outage"}}, "Publish"
    )
    app.extensions["notifications"] = NotificationService(
        enabled=True,
        topic_arn=ADMIN_ARN,
        admin_email="admin@tailorbooking.local",
        recipient_isolation_enabled=True,
        sns_client=failing_sns,
    )

    client = app.test_client()
    client.post(
        "/auth/login",
        data={"email": "aarav.mehta@example.com", "password": "CustomerTest123", "role": ROLE_CUSTOMER},
    )
    # Invalid booking (past date) -> NO SNS call at all
    bad = client.post(
        "/customer/book",
        data={
            "service_type": "Custom Dress Shirt",
            "garment_description": "Invalid past booking",
            "appointment_date": "2020-01-01",
            "appointment_slot": "09:00 AM - 11:00 AM",
            "pickup_date": "2020-01-02",
            "delivery_date": "2020-01-05",
            "pickup_address": "123 Street",
        },
    )
    assert bad.status_code == 400
    failing_sns.create_topic.assert_not_called()
    failing_sns.publish.assert_not_called()

    # Valid booking still succeeds even when SNS fails completely
    today = date.today()
    good = client.post(
        "/customer/book",
        data={
            "service_type": "Custom Dress Shirt",
            "fabric_type": "Cotton",
            "fabric_source": "Customer's own fabric",
            "garment_description": "White dress shirt with spread collar",
            "appointment_date": (today + timedelta(days=1)).isoformat(),
            "appointment_slot": "09:00 AM - 11:00 AM",
            "pickup_date": (today + timedelta(days=2)).isoformat(),
            "delivery_date": (today + timedelta(days=6)).isoformat(),
            "pickup_address": "123 Main Street, Hyderabad",
        },
        follow_redirects=False,
    )
    assert good.status_code == 302
    assert "/customer/orders/TB-" in good.headers["Location"]


def test_pending_confirmation_api_message_is_truthful():
    app = create_app(
        "testing",
        config_overrides={
            "WTF_CSRF_ENABLED": False,
            "ENABLE_SEED_DATA": True,
            "ADMIN_EMAIL": "admin@tailorbooking.local",
            "SEED_ADMIN_PASSWORD": "AdminTest123",
            "SEED_TAILOR_PASSWORD": "TailorTest123",
            "SEED_CUSTOMER_PASSWORD": "CustomerTest123",
        },
    )
    app.extensions["notifications"] = _make_isolated_service(FakeSNSClient())
    client = app.test_client()
    client.post(
        "/api/auth/login",
        json={"email": "aarav.mehta@example.com", "password": "CustomerTest123", "role": ROLE_CUSTOMER},
    )
    today = date.today()
    res = client.post(
        "/api/customer/orders",
        json={
            "service_type": "Tailored Trousers",
            "fabric_type": "Wool",
            "fabric_source": "Shop fabric",
            "garment_description": "Navy trousers",
            "appointment_date": (today + timedelta(days=1)).isoformat(),
            "appointment_slot": "11:00 AM - 01:00 PM",
            "pickup_date": (today + timedelta(days=2)).isoformat(),
            "delivery_date": (today + timedelta(days=7)).isoformat(),
            "pickup_address": "14 Jubilee Enclave, Hyderabad",
        },
    )
    assert res.status_code == 201
    body = res.get_json()
    assert body["notification"]["status"] == "pending_confirmation"
    assert "confirm your TailorBooking notification subscription" in body["message"]
    assert "email has been sent" not in body["message"]


def test_branded_email_templates_escape_html_and_include_plain_text():
    order = {
        "order_id": "TB-XSS-1",
        "service_type": "<script>alert(1)</script>",
        "service_category": "Stitching",
        "appointment_date": "2026-12-30",
        "appointment_slot": "09:00 AM - 11:00 AM",
        "pickup_date": "2026-12-31",
        "delivery_date": "2027-01-05",
        "fabric_type": "Silk",
        "fabric_source": "Shop fabric",
        "pickup_address": "<b>Addr</b>",
        "estimated_price": 2400,
        "status": "Pending",
        "progress_percent": 10,
    }
    rows = build_order_detail_rows(order)
    html_body = render_email_html(
        heading="Booking Confirmation",
        greeting="Hello <img src=x onerror=alert(1)>,",
        intro="Your order is confirmed.",
        rows=rows,
        notes=["Note <b>escaped</b>"],
    )
    text_body = render_email_text(
        greeting="Hello Customer,",
        intro="Your order is confirmed.",
        rows=rows,
    )
    assert "Tailor<span" in html_body
    assert "<script>" not in html_body
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html_body
    assert "&lt;img src=x onerror=alert(1)&gt;" in html_body
    assert "TB-XSS-1" in text_body
    assert "2026-12-30" in text_body
    assert "09:00 AM - 11:00 AM" in text_body
