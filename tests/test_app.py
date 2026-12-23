"""Comprehensive pytest suite for TailorBooking Phase 1."""

from __future__ import annotations

from datetime import date, timedelta
from unittest.mock import MagicMock

import pytest

from app import create_app
from models.constants import (
    APPROVAL_APPROVED,
    APPROVAL_PENDING,
    ROLE_ADMIN,
    ROLE_CUSTOMER,
    ROLE_TAILOR,
)
from services.auth_service import hash_password, verify_password
from services.dynamodb_repository import DynamoDBRepository, get_dynamodb_table_schemas
from services.notification_service import NotificationService

# Test-only credentials injected via runtime config (never hardcoded in app code)
TEST_ADMIN_PW = "AdminTest123"
TEST_TAILOR_PW = "TailorTest123"
TEST_CUST_PW = "CustomerTest123"


@pytest.fixture()
def app():
    application = create_app(
        "testing",
        config_overrides={
            "WTF_CSRF_ENABLED": False,
            "ENABLE_SEED_DATA": True,
            "ADMIN_EMAIL": "admin@tailorbooking.local",
            "SEED_ADMIN_PASSWORD": TEST_ADMIN_PW,
            "SEED_TAILOR_PASSWORD": TEST_TAILOR_PW,
            "SEED_CUSTOMER_PASSWORD": TEST_CUST_PW,
        },
    )
    return application


@pytest.fixture()
def client(app):
    return app.test_client()


@pytest.fixture()
def csrf_app():
    return create_app(
        "testing",
        config_overrides={
            "WTF_CSRF_ENABLED": True,
            "ENABLE_SEED_DATA": True,
            "ADMIN_EMAIL": "admin@tailorbooking.local",
            "SEED_ADMIN_PASSWORD": TEST_ADMIN_PW,
            "SEED_TAILOR_PASSWORD": TEST_TAILOR_PW,
            "SEED_CUSTOMER_PASSWORD": TEST_CUST_PW,
        },
    )


def _login(client, email: str, password: str, role: str):
    return client.post(
        "/auth/login",
        data={"email": email, "password": password, "role": role},
        follow_redirects=False,
    )


def test_public_landing_and_health(client):
    res = client.get("/")
    assert res.status_code == 200
    assert b"TailorBooking" in res.data
    assert b"Bespoke Two-Piece Suit" in res.data

    health = client.get("/health")
    assert health.status_code == 200
    payload = health.get_json()
    assert payload["status"] == "ok"
    assert payload["backend"] == "local"
    assert payload["sns_enabled"] is False


def test_password_hashing_uses_scrypt():
    pw_hash = hash_password("SecurePass99")
    assert pw_hash != "SecurePass99"
    assert pw_hash.startswith("scrypt:")
    assert verify_password(pw_hash, "SecurePass99") is True
    assert verify_password(pw_hash, "WrongPass99") is False


def test_csrf_protection_enabled_on_forms(csrf_app):
    client = csrf_app.test_client()
    res = client.post(
        "/auth/login",
        data={
            "email": "aarav.mehta@example.com",
            "password": TEST_CUST_PW,
            "role": ROLE_CUSTOMER,
        },
    )
    assert res.status_code == 400
    assert b"CSRF" in res.data


def test_production_requires_secret_key(monkeypatch):
    monkeypatch.delenv("SECRET_KEY", raising=False)
    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        create_app("production", config_overrides={"SECRET_KEY": ""})


def test_unauthenticated_dashboard_redirects(client):
    for path in ("/customer/dashboard", "/tailor/dashboard", "/admin/dashboard"):
        res = client.get(path)
        assert res.status_code == 302
        assert "/auth/login" in res.headers["Location"]


def test_rbac_blocks_cross_role_access(client):
    _login(client, "aarav.mehta@example.com", TEST_CUST_PW, ROLE_CUSTOMER)
    assert client.get("/customer/dashboard").status_code == 200
    assert client.get("/tailor/dashboard").status_code == 403
    assert client.get("/admin/dashboard").status_code == 403

    client.post("/auth/logout")
    _login(client, "vikram.tailor@example.com", TEST_TAILOR_PW, ROLE_TAILOR)
    assert client.get("/tailor/dashboard").status_code == 200
    assert client.get("/customer/dashboard").status_code == 403
    assert client.get("/admin/dashboard").status_code == 403

    client.post("/auth/logout")
    _login(client, "admin@tailorbooking.local", TEST_ADMIN_PW, ROLE_ADMIN)
    assert client.get("/admin/dashboard").status_code == 200
    assert client.get("/customer/dashboard").status_code == 403
    assert client.get("/tailor/dashboard").status_code == 403


def test_customer_registration_measurements_booking_and_sns(app, client):
    # Register new customer
    res = client.post(
        "/auth/register",
        data={
            "full_name": "Neha Kapoor",
            "email": "neha.kapoor@example.com",
            "phone": "+91 99887 76655",
            "address": "42 Marine Drive",
            "city": "Mumbai",
            "postal_code": "400020",
            "password": "Password123",
            "confirm_password": "Password123",
        },
        follow_redirects=False,
    )
    assert res.status_code == 302
    assert res.headers["Location"].endswith("/customer/dashboard")

    # Update profile
    prof_res = client.post(
        "/customer/profile",
        data={
            "full_name": "Neha K. Sharma",
            "phone": "+91 99887 76655",
            "address": "45 Marine Drive",
            "city": "Mumbai",
            "postal_code": "400020",
        },
        follow_redirects=True,
    )
    assert prof_res.status_code == 200
    assert b"Your profile has been updated." in prof_res.data

    # Save body measurements
    meas_res = client.post(
        "/customer/measurements",
        data={
            "measurement_unit": "inches",
            "chest": "36.0",
            "waist": "28.5",
            "hip": "38.0",
            "shoulder": "15.2",
            "measurement_notes": "Tailored evening fit",
        },
        follow_redirects=True,
    )
    assert meas_res.status_code == 200
    assert b"Body measurements saved successfully." in meas_res.data

    # Book a service and confirm SNS mock notification fired
    today = date.today()
    book_res = client.post(
        "/customer/book",
        data={
            "service_type": "Custom Dress Shirt",
            "fabric_type": "Linen",
            "fabric_source": "Atelier Collection",
            "fabric_color": "Powder blue",
            "garment_quantity": "2",
            "design_preferences": "Mandarin collar, slim fit, mother of pearl buttons",
            "garment_description": "Powder blue mandarin collar linen shirt",
            "appointment_date": (today + timedelta(days=1)).isoformat(),
            "appointment_slot": "11:00 AM - 01:00 PM",
            "pickup_date": (today + timedelta(days=2)).isoformat(),
            "delivery_date": (today + timedelta(days=7)).isoformat(),
            "pickup_address": "45 Marine Drive, Mumbai 400020",
            "special_instructions": "Mother of pearl buttons",
        },
        follow_redirects=True,
    )
    assert book_res.status_code == 200
    assert b"Custom Dress Shirt" in book_res.data
    assert b"36.0" in book_res.data  # measurement snapshot attached

    notif_log = app.extensions["notifications"].sent_log
    assert len(notif_log) == 1
    assert notif_log[0]["recipient"] == "neha.kapoor@example.com"
    assert notif_log[0]["channel"] == "local_mock"
    assert "Service Type:" in notif_log[0]["message"]
    assert "Appointment Date:" in notif_log[0]["message"]
    assert "Pickup Date:" in notif_log[0]["message"]
    assert "Delivery Date:" in notif_log[0]["message"]

    order_id = notif_log[0]["order_id"]
    saved_order = app.extensions["repository"].get_order_by_id(order_id)
    assert saved_order["fabric_source"] == "Atelier Collection"
    assert saved_order["fabric_type"] == "Linen"
    assert saved_order["fabric_color"] == "Powder blue"
    assert saved_order["garment_quantity"] == 2
    assert saved_order["design_preferences"].startswith("Mandarin collar")

    # Submit feedback
    fb_res = client.post(
        "/customer/feedback",
        data={
            "order_id": order_id,
            "rating": "5",
            "comments": "Smooth scheduling experience and fast pickup.",
        },
        follow_redirects=True,
    )
    assert fb_res.status_code == 200
    assert b"Thank you! Your feedback has been submitted." in fb_res.data

    # Raise complaint/escalation
    esc_res = client.post(
        "/customer/complaints",
        data={
            "order_id": order_id,
            "category": "Pickup Scheduling Issue",
            "priority": "High",
            "subject": "Request evening pickup window",
            "description": "Please shift pickup window to after 6 PM if possible.",
        },
        follow_redirects=True,
    )
    assert esc_res.status_code == 200
    assert b"Request evening pickup window" in esc_res.data


def test_tailor_approval_assignment_progress_and_admin_management(app, client):
    # Pending tailor cannot sign in before admin approval
    pending_res = _login(client, "rohan.tailor@example.com", TEST_TAILOR_PW, ROLE_TAILOR)
    assert pending_res.status_code == 403
    assert b"pending administrator approval" in pending_res.data

    # New tailor registration defaults to pending
    reg_res = client.post(
        "/auth/register/tailor",
        data={
            "full_name": "Karan Joshi",
            "email": "karan.tailor@example.com",
            "phone": "+91 91234 56789",
            "specialty": "Bespoke Suits",
            "experience_years": "9",
            "shop_address": "Studio 12, Pune",
            "bio": "Structured wool blazers and tuxedos.",
            "password": "TailorPass99",
            "confirm_password": "TailorPass99",
        },
        follow_redirects=False,
    )
    assert reg_res.status_code == 302
    repo = app.extensions["repository"]
    karan = repo.get_tailor_by_email("karan.tailor@example.com")
    assert karan is not None
    assert karan["approval_status"] == APPROVAL_PENDING

    # Admin logs in, approves Rohan, edits profile, assigns order TB-2026-1004 to Rohan
    _login(client, "admin@tailorbooking.local", TEST_ADMIN_PW, ROLE_ADMIN)
    approve_res = client.post(
        "/admin/tailors/TLR-2003/decision",
        data={"action": "approve"},
        follow_redirects=True,
    )
    assert approve_res.status_code == 200
    assert repo.get_tailor_by_id("TLR-2003")["approval_status"] == APPROVAL_APPROVED

    assign_res = client.post(
        "/admin/orders/TB-2026-1004/assign",
        data={"tailor_id": "TLR-2003", "status": "Assigned"},
        follow_redirects=True,
    )
    assert assign_res.status_code == 200
    assigned_order = repo.get_order_by_id("TB-2026-1004")
    assert assigned_order["tailor_id"] == "TLR-2003"
    assert assigned_order["status"] == "Assigned"

    # Admin responds to feedback and resolves escalation
    fb_resp = client.post(
        "/admin/feedback",
        data={"feedback_id": "FDB-3001", "admin_response": "Thank you for trusting us!"},
        follow_redirects=True,
    )
    assert fb_resp.status_code == 200
    assert repo.get_feedback_by_id("FDB-3001")["admin_response"] == "Thank you for trusting us!"

    esc_resp = client.post(
        "/admin/escalations",
        data={
            "escalation_id": "ESC-4001",
            "status": "Resolved",
            "priority": "Medium",
            "admin_notes": "Rescheduled trial fitting to 04:00 PM slot.",
        },
        follow_redirects=True,
    )
    assert esc_resp.status_code == 200
    assert repo.get_escalation_by_id("ESC-4001")["status"] == "Resolved"

    # Admin rejects Karan
    client.post(f"/admin/tailors/{karan['tailor_id']}/decision", data={"action": "reject"})
    assert repo.get_tailor_by_id(karan["tailor_id"])["approval_status"] == "rejected"

    # Rohan logs in, views assigned order & measurements, updates progress to Completed
    client.post("/auth/logout")
    login_res = _login(client, "rohan.tailor@example.com", TEST_TAILOR_PW, ROLE_TAILOR)
    assert login_res.status_code == 302
    assert res_page_has_text(client.get("/tailor/schedule"), "TB-2026-1004")

    detail = client.get("/tailor/orders/TB-2026-1004")
    assert detail.status_code == 200
    assert b"Customer Measurements" in detail.data

    upd = client.post(
        "/tailor/orders/TB-2026-1004",
        data={
            "status": "Completed",
            "progress_percent": "100",
            "progress_note": "Alterations pressed, quality checked, and delivered.",
        },
        follow_redirects=True,
    )
    assert upd.status_code == 200
    assert repo.get_order_by_id("TB-2026-1004")["status"] == "Completed"
    assert repo.get_tailor_by_id("TLR-2003")["completed_orders"] == 1


def res_page_has_text(response, needle: str) -> bool:
    return response.status_code == 200 and needle.encode() in response.data


def test_dynamodb_schema_definitions_and_repository_adapter():
    table_names = {
        "customers": "TB_Customers",
        "tailors": "TB_Tailors",
        "orders": "TB_Orders",
        "feedback": "TB_Feedback",
        "escalations": "TB_Escalations",
    }
    schemas = get_dynamodb_table_schemas(table_names)
    assert len(schemas) == 5
    pk_map = {s["TableName"]: s["KeySchema"][0]["AttributeName"] for s in schemas}
    assert pk_map == {
        "TB_Customers": "customer_id",
        "TB_Tailors": "tailor_id",
        "TB_Orders": "order_id",
        "TB_Feedback": "feedback_id",
        "TB_Escalations": "escalation_id",
    }

    # Verify DynamoDBRepository calls Table.put_item / query properly using a mock resource
    mock_table = MagicMock()
    mock_table.get_item.return_value = {"Item": {"customer_id": "CUST-1", "email": "a@b.com"}}
    mock_table.query.return_value = {"Items": [{"order_id": "TB-1", "estimated_price": 950}]}
    mock_resource = MagicMock()
    mock_resource.Table.return_value = mock_table

    repo = DynamoDBRepository(
        region_name="ap-south-1",
        table_names=table_names,
        dynamodb_resource=mock_resource,
    )
    repo.save_order(
        {
            "order_id": "TB-1",
            "customer_id": "CUST-1",
            "tailor_id": "",
            "estimated_price": 950.5,
            "created_at": "2026-01-01T00:00:00+00:00",
        }
    )
    put_kwargs = mock_table.put_item.call_args.kwargs
    assert "tailor_id" not in put_kwargs["Item"]  # empty GSI key omitted safely
    assert repo.get_customer_by_id("CUST-1")["email"] == "a@b.com"
    assert repo.list_orders_by_customer("CUST-1")[0]["order_id"] == "TB-1"


def test_sns_notification_service_live_mock_client():
    fake_sns = MagicMock()
    fake_sns.publish.return_value = {"MessageId": "msg-abc-123"}
    service = NotificationService(
        enabled=True,
        topic_arn="arn:aws:sns:ap-south-1:123456789012:TailorBookingAlerts",
        region_name="ap-south-1",
        sns_client=fake_sns,
    )
    result = service.send_booking_confirmation(
        {
            "order_id": "TB-2026-9999",
            "customer_name": "Test User",
            "customer_email": "test@example.com",
            "service_type": "Tailored Trousers",
            "service_category": "Stitching",
            "appointment_date": "2026-12-25",
            "appointment_slot": "09:00 AM - 11:00 AM",
            "pickup_date": "2026-12-26",
            "delivery_date": "2026-12-31",
            "pickup_address": "123 Cloud Lane",
            "estimated_price": 1200,
            "status": "Pending",
        }
    )
    assert result["status"] == "sent"
    assert result["message_id"] == "msg-abc-123"
    fake_sns.publish.assert_called_once()
