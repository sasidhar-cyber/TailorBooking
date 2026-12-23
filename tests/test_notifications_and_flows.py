"""End-to-end tests for role-based notifications, booking updates, cancellation, and consistency."""

from __future__ import annotations

from datetime import date, timedelta
from unittest.mock import MagicMock

import pytest
from botocore.exceptions import ClientError

from app import create_app
from models.constants import ROLE_ADMIN, ROLE_CUSTOMER, ROLE_TAILOR
from services.notification_service import NotificationService

TEST_ADMIN_PW = "AdminTest123"
TEST_TAILOR_PW = "TailorTest123"
TEST_CUST_PW = "CustomerTest123"


@pytest.fixture()
def app():
    return create_app(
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


@pytest.fixture()
def client(app):
    return app.test_client()


def _login(client, email: str, password: str, role: str):
    return client.post(
        "/auth/login",
        data={"email": email, "password": password, "role": role},
        follow_redirects=False,
    )


def test_full_customer_tailor_admin_notification_matrix(app, client):
    notif = app.extensions["notifications"]
    today = date.today()

    # 1. Customer registration triggers customer + admin alerts
    reg = client.post(
        "/auth/register",
        data={
            "full_name": "Riya Sen",
            "email": "riya.sen@example.com",
            "phone": "+91 90000 12345",
            "address": "10 Lake View",
            "city": "Kolkata",
            "postal_code": "700001",
            "password": "Password123",
            "confirm_password": "Password123",
        },
    )
    assert reg.status_code == 302
    assert any(n["event_type"] == "CUSTOMER_REGISTERED" and n["recipient"] == "riya.sen@example.com" for n in notif.sent_log)
    assert any(n["event_type"] == "ADMIN_NEW_CUSTOMER" and n["recipient"] == "admin@tailorbooking.local" for n in notif.sent_log)

    # 2. Booking creation triggers customer + admin alerts
    book = client.post(
        "/customer/book",
        data={
            "service_type": "Custom Dress Shirt",
            "fabric_type": "Cotton",
            "fabric_source": "Customer's own fabric",
            "garment_description": "Sky blue tailored shirt with spread collar",
            "appointment_date": (today + timedelta(days=1)).isoformat(),
            "appointment_slot": "09:00 AM - 11:00 AM",
            "pickup_date": (today + timedelta(days=2)).isoformat(),
            "delivery_date": (today + timedelta(days=6)).isoformat(),
            "pickup_address": "10 Lake View, Kolkata 700001",
        },
    )
    assert book.status_code == 302
    order_id = book.headers["Location"].rstrip("/").split("/")[-1]
    assert any(n["event_type"] == "BOOKING_CONFIRMED" and n["order_id"] == order_id for n in notif.sent_log)
    assert any(n["event_type"] == "ADMIN_NEW_BOOKING" and n["order_id"] == order_id for n in notif.sent_log)

    # 3. Customer updates fabric source and delivery date
    upd = client.post(
        f"/customer/orders/{order_id}/update",
        data={
            "fabric_type": "Linen",
            "fabric_source": "Shop fabric",
            "appointment_date": (today + timedelta(days=1)).isoformat(),
            "appointment_slot": "09:00 AM - 11:00 AM",
            "pickup_date": (today + timedelta(days=2)).isoformat(),
            "delivery_date": (today + timedelta(days=8)).isoformat(),
            "pickup_address": "10 Lake View, Kolkata 700001",
            "special_instructions": "Pearl buttons",
        },
        follow_redirects=True,
    )
    assert upd.status_code == 200
    repo = app.extensions["repository"]
    assert repo.get_order_by_id(order_id)["fabric_source"] == "Shop fabric"
    assert any(n["event_type"] == "ORDER_DETAILS_UPDATED" and n["order_id"] == order_id for n in notif.sent_log)

    # 4. Admin assigns order to Vikram -> notifies tailor + customer + admin
    client.post("/auth/logout")
    _login(client, "admin@tailorbooking.local", TEST_ADMIN_PW, ROLE_ADMIN)
    vikram_before = repo.get_tailor_by_id("TLR-2001")["completed_orders"]
    assign = client.post(
        f"/admin/orders/{order_id}/assign",
        data={"tailor_id": "TLR-2001", "status": "Assigned"},
        follow_redirects=True,
    )
    assert assign.status_code == 200
    assert any(n["event_type"] == "TAILOR_ORDER_ASSIGNED" and n["recipient"] == "vikram.tailor@example.com" for n in notif.sent_log)
    assert any(n["event_type"] == "ORDER_ASSIGNED" and n["recipient"] == "riya.sen@example.com" for n in notif.sent_log)

    # Re-submitting identical admin state creates no duplicate history entries
    hist_len = len(repo.get_order_by_id(order_id)["status_history"])
    client.post(
        f"/admin/orders/{order_id}/assign",
        data={"tailor_id": "TLR-2001", "status": "Assigned"},
        follow_redirects=True,
    )
    assert len(repo.get_order_by_id(order_id)["status_history"]) == hist_len

    # 5. Customer updates measurements while order is active -> notifies customer + assigned tailor
    client.post("/auth/logout")
    _login(client, "riya.sen@example.com", "Password123", ROLE_CUSTOMER)
    m_res = client.post(
        "/customer/measurements",
        data={"measurement_unit": "inches", "chest": "35.5", "waist": "28.0"},
        follow_redirects=True,
    )
    assert m_res.status_code == 200
    assert any(n["event_type"] == "MEASUREMENTS_UPDATED" and n["recipient"] == "riya.sen@example.com" for n in notif.sent_log)
    assert any(n["event_type"] == "TAILOR_MEASUREMENTS_UPDATED" and n["recipient"] == "vikram.tailor@example.com" for n in notif.sent_log)

    # 6. Tailor updates status & delivery date -> notifies customer + admin
    client.post("/auth/logout")
    _login(client, "vikram.tailor@example.com", TEST_TAILOR_PW, ROLE_TAILOR)
    t_upd = client.post(
        f"/tailor/orders/{order_id}",
        data={
            "status": "In Progress",
            "progress_percent": "50",
            "progress_note": "Pattern cut and basting started.",
            "delivery_date": (today + timedelta(days=9)).isoformat(),
        },
        follow_redirects=True,
    )
    assert t_upd.status_code == 200
    assert any(n["event_type"] == "ORDER_STITCHING_STARTED" and n["recipient"] == "riya.sen@example.com" for n in notif.sent_log)
    assert any(n["event_type"] == "ADMIN_ORDER_STATUS_CHANGED" and n["recipient"] == "admin@tailorbooking.local" for n in notif.sent_log)

    # 7. Admin marks Completed -> increments assigned tailor completed_orders consistently
    client.post("/auth/logout")
    _login(client, "admin@tailorbooking.local", TEST_ADMIN_PW, ROLE_ADMIN)
    client.post(
        f"/admin/orders/{order_id}/assign",
        data={"tailor_id": "TLR-2001", "status": "Completed"},
        follow_redirects=True,
    )
    assert repo.get_tailor_by_id("TLR-2001")["completed_orders"] == vikram_before + 1
    assert any(n["event_type"] == "ORDER_COMPLETED" and n["recipient"] == "riya.sen@example.com" for n in notif.sent_log)


def test_customer_cancel_and_blocked_when_in_progress(app, client):
    _login(client, "priya.nair@example.com", TEST_CUST_PW, ROLE_CUSTOMER)
    # TB-2026-1004 is Pending -> cancellable
    cancel = client.post(
        "/customer/orders/TB-2026-1004/cancel",
        data={"cancel_reason": "Travel plan changed"},
        follow_redirects=True,
    )
    assert cancel.status_code == 200
    assert app.extensions["repository"].get_order_by_id("TB-2026-1004")["status"] == "Cancelled"
    notif = app.extensions["notifications"]
    assert any(n["event_type"] == "ORDER_CANCELLED" and n["order_id"] == "TB-2026-1004" for n in notif.sent_log)
    assert any(n["event_type"] == "ADMIN_ORDER_CANCELLED" and n["order_id"] == "TB-2026-1004" for n in notif.sent_log)

    # Cross-customer cancel attempt is blocked with 404
    cross = client.post("/api/customer/orders/TB-2026-1001/cancel", json={"cancel_reason": "Other customer"})
    assert cross.status_code == 404

    # In Progress order cannot be cancelled online via API
    client.post("/auth/logout")
    _login(client, "aarav.mehta@example.com", TEST_CUST_PW, ROLE_CUSTOMER)
    resp = client.post("/api/customer/orders/TB-2026-1001/cancel", json={"cancel_reason": "Changed mind"})
    assert resp.status_code == 400


def test_cannot_register_with_admin_email(client):
    res = client.post(
        "/auth/register",
        data={
            "full_name": "Impostor",
            "email": "admin@tailorbooking.local",
            "phone": "+91 90000 00000",
            "password": "Password123",
            "confirm_password": "Password123",
        },
    )
    assert res.status_code == 400
    api_res = client.post(
        "/api/auth/register",
        json={
            "full_name": "Impostor",
            "email": "admin@tailorbooking.local",
            "phone": "+91 90000 00000",
            "password": "Password123",
            "confirm_password": "Password123",
        },
    )
    assert api_res.status_code == 409


def test_notification_dedupe_and_sns_failure_isolation():
    fake_sns = MagicMock()
    fake_sns.publish.return_value = {"MessageId": "msg-1"}
    svc = NotificationService(
        enabled=True,
        topic_arn="arn:aws:sns:ap-south-1:123456789012:TestTopic",
        region_name="ap-south-1",
        admin_email="admin@tailorbooking.local",
        sns_client=fake_sns,
    )
    order = {"order_id": "TB-TEST-1", "customer_name": "A", "customer_email": "a@example.com"}
    first = svc.send_booking_confirmation(order)
    second = svc.send_booking_confirmation(order)
    assert first["status"] == "sent"
    assert first["delivery_scope"] == "topic_broadcast"
    assert second["status"] == "skipped_duplicate"
    assert fake_sns.publish.call_count == 1

    # SNS failure does not raise
    fake_sns.publish.side_effect = ClientError(
        {"Error": {"Code": "InternalError", "Message": "SNS unavailable"}}, "Publish"
    )
    err_res = svc.notify_system_error("TestContext", "Simulated error")
    assert err_res is not None
    assert err_res["status"] == "failed"


def test_measurements_validation_preserves_field_groups(client):
    _login(client, "aarav.mehta@example.com", TEST_CUST_PW, ROLE_CUSTOMER)
    res = client.post("/customer/measurements", data={"measurement_unit": "inches", "chest": "-1"})
    assert res.status_code == 400
    assert b"Upper Body" in res.data
    assert b"Lower Body" in res.data


def test_no_backend_labels_on_any_rendered_dashboard_page(app, client):
    app.config["DATA_BACKEND"] = "dynamodb"
    _login(client, "admin@tailorbooking.local", TEST_ADMIN_PW, ROLE_ADMIN)
    for path in (
        "/admin/dashboard",
        "/admin/orders",
        "/admin/tailors",
        "/admin/customers",
        "/admin/feedback",
        "/admin/escalations",
    ):
        html = client.get(path).get_data(as_text=True).lower()
        assert "dynamodb" not in html, f"Found 'dynamodb' on {path}"
        assert "backend-tag" not in html, f"Found 'backend-tag' on {path}"
    dash_html = client.get("/admin/dashboard").get_data(as_text=True)
    assert "Manage Orders" in dash_html


def test_tailor_registration_approval_and_rejection_notifications(app, client):
    notif = app.extensions["notifications"]
    reg = client.post(
        "/auth/register/tailor",
        data={
            "full_name": "Sana Mirza",
            "email": "sana.tailor@example.com",
            "phone": "+91 90011 22334",
            "specialty": "Bridal & Evening Wear",
            "experience_years": "7",
            "shop_address": "Studio 3, Mumbai",
            "bio": "Bridal blouses and couture.",
            "password": "TailorPass99",
            "confirm_password": "TailorPass99",
        },
    )
    assert reg.status_code == 302
    assert any(
        n["event_type"] == "ADMIN_NEW_TAILOR_APPLICATION"
        and n["recipient"] == "admin@tailorbooking.local"
        for n in notif.sent_log
    )

    repo = app.extensions["repository"]
    sana = repo.get_tailor_by_email("sana.tailor@example.com")
    assert sana is not None

    _login(client, "admin@tailorbooking.local", TEST_ADMIN_PW, ROLE_ADMIN)
    client.post(f"/admin/tailors/{sana['tailor_id']}/decision", data={"action": "approve"})
    assert any(
        n["event_type"] == "TAILOR_APPROVED"
        and n["recipient"] == "sana.tailor@example.com"
        for n in notif.sent_log
    )

    client.post(f"/admin/tailors/{sana['tailor_id']}/decision", data={"action": "reject"})
    assert any(
        n["event_type"] == "TAILOR_REJECTED"
        and n["recipient"] == "sana.tailor@example.com"
        for n in notif.sent_log
    )


def test_tailor_reassignment_and_unassignment_notifications(app, client):
    notif = app.extensions["notifications"]
    _login(client, "admin@tailorbooking.local", TEST_ADMIN_PW, ROLE_ADMIN)

    # TB-2026-1001 starts assigned to TLR-2001 (Vikram) -> reassign to TLR-2002 (Meera)
    r1 = client.post(
        "/admin/orders/TB-2026-1001/assign",
        data={"tailor_id": "TLR-2002", "status": "In Progress"},
        follow_redirects=True,
    )
    assert r1.status_code == 200
    assert any(
        n["event_type"] == "TAILOR_ORDER_ASSIGNED"
        and n["recipient"] == "meera.tailor@example.com"
        and n["order_id"] == "TB-2026-1001"
        for n in notif.sent_log
    )
    assert any(
        n["event_type"] == "TAILOR_ORDER_REASSIGNED"
        and n["recipient"] == "vikram.tailor@example.com"
        and n["order_id"] == "TB-2026-1001"
        for n in notif.sent_log
    )

    # Now unassign Meera (back to Pending)
    r2 = client.post(
        "/admin/orders/TB-2026-1001/assign",
        data={"tailor_id": "", "status": "Pending"},
        follow_redirects=True,
    )
    assert r2.status_code == 200
    assert any(
        n["event_type"] == "TAILOR_ORDER_UNASSIGNED"
        and n["recipient"] == "meera.tailor@example.com"
        and n["order_id"] == "TB-2026-1001"
        for n in notif.sent_log
    )


def test_tailor_cannot_modify_cancelled_or_completed_order_html_and_api(app, client):
    repo = app.extensions["repository"]
    # Cancel TB-2026-1001 as admin first
    _login(client, "admin@tailorbooking.local", TEST_ADMIN_PW, ROLE_ADMIN)
    client.post(
        "/admin/orders/TB-2026-1001/assign",
        data={"tailor_id": "TLR-2001", "status": "Cancelled"},
    )
    assert repo.get_order_by_id("TB-2026-1001")["status"] == "Cancelled"
    vikram_completed_before = repo.get_tailor_by_id("TLR-2001")["completed_orders"]

    # Tailor tries to modify Cancelled order via HTML and API
    client.post("/auth/logout")
    _login(client, "vikram.tailor@example.com", TEST_TAILOR_PW, ROLE_TAILOR)

    html_res = client.post(
        "/tailor/orders/TB-2026-1001",
        data={"status": "Completed", "progress_percent": "100", "progress_note": "Try reopen"},
        follow_redirects=True,
    )
    assert b"Cancelled orders cannot be modified" in html_res.data
    assert repo.get_order_by_id("TB-2026-1001")["status"] == "Cancelled"
    assert repo.get_tailor_by_id("TLR-2001")["completed_orders"] == vikram_completed_before

    api_res = client.patch(
        "/api/tailor/orders/TB-2026-1001",
        json={"status": "In Progress", "progress_percent": 50, "progress_note": "Try reopen"},
    )
    assert api_res.status_code == 400
    assert repo.get_order_by_id("TB-2026-1001")["status"] == "Cancelled"

    # TB-2026-1002 is already Completed -> tailor cannot modify via HTML or API
    comp_html = client.post(
        "/tailor/orders/TB-2026-1002",
        data={"status": "In Progress", "progress_percent": "80", "progress_note": "Reopen"},
        follow_redirects=True,
    )
    assert b"Completed orders cannot be modified" in comp_html.data
    assert repo.get_order_by_id("TB-2026-1002")["status"] == "Completed"
    assert repo.get_tailor_by_id("TLR-2001")["completed_orders"] == vikram_completed_before

    comp_api = client.patch(
        "/api/tailor/orders/TB-2026-1002",
        json={"status": "Completed", "progress_percent": 100, "progress_note": "Re-complete"},
    )
    assert comp_api.status_code == 400
    assert repo.get_tailor_by_id("TLR-2001")["completed_orders"] == vikram_completed_before


def test_completed_orders_not_double_counted_across_status_cycling(app, client):
    repo = app.extensions["repository"]
    _login(client, "admin@tailorbooking.local", TEST_ADMIN_PW, ROLE_ADMIN)
    vikram_before = repo.get_tailor_by_id("TLR-2001")["completed_orders"]

    # TB-2026-1001: In Progress -> Completed (count +1)
    client.post(
        "/admin/orders/TB-2026-1001/assign",
        data={"tailor_id": "TLR-2001", "status": "Completed"},
    )
    assert repo.get_tailor_by_id("TLR-2001")["completed_orders"] == vikram_before + 1
    assert repo.get_order_by_id("TB-2026-1001")["completion_counted"] is True

    # Cycle Completed -> In Progress -> Completed (count must stay +1)
    client.post(
        "/admin/orders/TB-2026-1001/assign",
        data={"tailor_id": "TLR-2001", "status": "In Progress"},
    )
    client.post(
        "/admin/orders/TB-2026-1001/assign",
        data={"tailor_id": "TLR-2001", "status": "Completed"},
    )
    assert repo.get_tailor_by_id("TLR-2001")["completed_orders"] == vikram_before + 1

    # Also verify via API route cycling
    client.patch("/api/admin/orders/TB-2026-1001", json={"tailor_id": "TLR-2001", "status": "In Progress"})
    client.patch("/api/admin/orders/TB-2026-1001", json={"tailor_id": "TLR-2001", "status": "Completed"})
    assert repo.get_tailor_by_id("TLR-2001")["completed_orders"] == vikram_before + 1


def test_combined_status_and_delivery_update_sends_single_alert_and_no_self_notify(app, client):
    notif = app.extensions["notifications"]
    today = date.today()
    _login(client, "vikram.tailor@example.com", TEST_TAILOR_PW, ROLE_TAILOR)

    new_delivery = (today + timedelta(days=10)).isoformat()
    res = client.post(
        "/tailor/orders/TB-2026-1001",
        data={
            "status": "Ready for Fitting",
            "progress_percent": "75",
            "progress_note": "Ready for trial fitting.",
            "delivery_date": new_delivery,
        },
        follow_redirects=True,
    )
    assert res.status_code == 200
    events = [n for n in notif.sent_log if n["order_id"] == "TB-2026-1001"]
    cust_events = [n for n in events if n["recipient_role"] == "customer"]
    admin_events = [n for n in events if n["recipient_role"] == "admin"]
    tailor_events = [n for n in events if n["recipient_role"] == "tailor"]
    assert len(cust_events) == 1
    assert len(admin_events) == 1
    assert len(tailor_events) == 0  # no self-notification
    assert new_delivery in cust_events[0]["message"]
    assert "Schedule Updates:" in cust_events[0]["message"]

    # Delivery-date-only update by tailor also must NOT self-notify the tailor
    notif.sent_log.clear()
    new_delivery_2 = (today + timedelta(days=12)).isoformat()
    res2 = client.patch(
        "/api/tailor/orders/TB-2026-1001",
        json={
            "status": "Ready for Fitting",
            "progress_percent": 75,
            "progress_note": "Ready for trial fitting.",
            "delivery_date": new_delivery_2,
        },
    )
    assert res2.status_code == 200
    events2 = [n for n in notif.sent_log if n["order_id"] == "TB-2026-1001"]
    assert sum(1 for n in events2 if n["recipient_role"] == "customer") == 1
    assert sum(1 for n in events2 if n["recipient_role"] == "admin") == 1
    assert sum(1 for n in events2 if n["recipient_role"] == "tailor") == 0


def test_same_status_reassignment_notifies_customer_and_both_tailors_without_duplicates(app, client):
    notif = app.extensions["notifications"]
    _login(client, "admin@tailorbooking.local", TEST_ADMIN_PW, ROLE_ADMIN)

    # Reassign TB-2026-1001 from TLR-2001 (Vikram) to TLR-2002 (Meera), keeping status "In Progress"
    client.post(
        "/admin/orders/TB-2026-1001/assign",
        data={"tailor_id": "TLR-2002", "status": "In Progress"},
    )
    cust_notifs = [
        n for n in notif.sent_log
        if n["order_id"] == "TB-2026-1001" and n["recipient"] == "aarav.mehta@example.com"
    ]
    assert len(cust_notifs) == 1
    assert cust_notifs[0]["event_type"] == "ORDER_REASSIGNED"
    assert any(
        n["event_type"] == "TAILOR_ORDER_REASSIGNED"
        and n["recipient"] == "vikram.tailor@example.com"
        for n in notif.sent_log
    )
    assert any(
        n["event_type"] == "TAILOR_ORDER_ASSIGNED"
        and n["recipient"] == "meera.tailor@example.com"
        for n in notif.sent_log
    )

    # Reassign WITH status change -> customer gets only ONE notification (no duplicate)
    notif.sent_log.clear()
    client.post(
        "/admin/orders/TB-2026-1001/assign",
        data={"tailor_id": "TLR-2001", "status": "Ready for Fitting"},
    )
    cust_notifs_2 = [
        n for n in notif.sent_log
        if n["order_id"] == "TB-2026-1001" and n["recipient"] == "aarav.mehta@example.com"
    ]
    assert len(cust_notifs_2) == 1


def test_http_500_alert_does_not_include_raw_arbitrary_path(app, client):
    app.config["TESTING"] = False
    app.config["PROPAGATE_EXCEPTIONS"] = False

    @app.route("/__secret_probe__/<path:anything>")
    def _boom_path(anything):
        raise RuntimeError("boom")

    sentinel = "SENSITIVE_ARBITRARY_PATH_TOKEN_12345"
    resp = client.get(f"/__secret_probe__/{sentinel}")
    assert resp.status_code == 500
    notif = app.extensions["notifications"]
    alerts = [n for n in notif.sent_log if n["event_type"] == "ADMIN_SYSTEM_ERROR"]
    assert len(alerts) == 1
    assert sentinel not in alerts[0]["subject"]
    assert sentinel not in alerts[0]["message"]
    assert "_boom_path" in alerts[0]["subject"]


def test_dedupe_hashes_full_note_text_after_first_40_chars():
    svc = NotificationService(enabled=False, admin_email="admin@tailorbooking.local")
    shared_prefix = "P" * 45
    base_order = {
        "order_id": "TB-HASH-1",
        "customer_name": "Test Customer",
        "customer_email": "hash@example.com",
        "status": "In Progress",
        "progress_percent": 50,
        "updated_at": "2026-12-23T10:00:00+00:00",
    }
    r1 = svc.notify_order_status_changed(
        base_order,
        prev_status="In Progress",
        new_status="In Progress",
        actor="Tailor",
        note=shared_prefix + " variant ALPHA",
    )
    r2 = svc.notify_order_status_changed(
        base_order,
        prev_status="In Progress",
        new_status="In Progress",
        actor="Tailor",
        note=shared_prefix + " variant BETA",
    )
    assert r1[0]["status"] == "simulated"
    assert r2[0]["status"] == "simulated"

    # Repeating the exact same note IS deduplicated
    r3 = svc.notify_order_status_changed(
        base_order,
        prev_status="In Progress",
        new_status="In Progress",
        actor="Tailor",
        note=shared_prefix + " variant BETA",
    )
    assert r3[0]["status"] == "skipped_duplicate"

    # Same check for feedback responses sharing >40 char prefix
    fb_base = {
        "feedback_id": "FDB-HASH-1",
        "order_id": "TB-HASH-1",
        "customer_name": "Test Customer",
    }
    f1 = svc.notify_feedback_response(
        {**fb_base, "admin_response": shared_prefix + " reply ONE"}, "hash@example.com"
    )
    f2 = svc.notify_feedback_response(
        {**fb_base, "admin_response": shared_prefix + " reply TWO"}, "hash@example.com"
    )
    assert f1[0]["status"] == "simulated"
    assert f2[0]["status"] == "simulated"


def test_progress_only_update_emits_distinct_event(app, client):
    notif = app.extensions["notifications"]
    _login(client, "vikram.tailor@example.com", TEST_TAILOR_PW, ROLE_TAILOR)

    # TB-2026-1001 is already "In Progress" at 60% -> update to 75% keeping same status
    res = client.post(
        "/tailor/orders/TB-2026-1001",
        data={
            "status": "In Progress",
            "progress_percent": "75",
            "progress_note": "Trial fitting adjustments underway.",
        },
        follow_redirects=True,
    )
    assert res.status_code == 200
    order_events = [n["event_type"] for n in notif.sent_log if n["order_id"] == "TB-2026-1001"]
    assert "ORDER_PROGRESS_UPDATED" in order_events
    assert "ADMIN_ORDER_PROGRESS_UPDATED" in order_events
    assert "ORDER_STITCHING_STARTED" not in order_events


def test_feedback_and_escalation_notifications(app, client):
    notif = app.extensions["notifications"]
    _login(client, "aarav.mehta@example.com", TEST_CUST_PW, ROLE_CUSTOMER)

    client.post(
        "/customer/feedback",
        data={
            "order_id": "TB-2026-1002",
            "rating": "5",
            "comments": "Crisp collar stitching and on-time delivery.",
        },
    )
    assert any(
        n["event_type"] == "ADMIN_NEW_FEEDBACK"
        and n["recipient"] == "admin@tailorbooking.local"
        for n in notif.sent_log
    )

    client.post(
        "/customer/complaints",
        data={
            "order_id": "TB-2026-1001",
            "category": "Delayed Delivery",
            "priority": "High",
            "subject": "Urgent wedding date update",
            "description": "Please ensure the suit is ready two days earlier than planned.",
        },
    )
    assert any(
        n["event_type"] == "ADMIN_NEW_ESCALATION"
        and n["recipient"] == "admin@tailorbooking.local"
        for n in notif.sent_log
    )

    repo = app.extensions["repository"]
    fb = repo.list_feedback()[0]
    esc = repo.list_escalations()[0]

    client.post("/auth/logout")
    _login(client, "admin@tailorbooking.local", TEST_ADMIN_PW, ROLE_ADMIN)

    client.post(
        "/admin/feedback",
        data={"feedback_id": fb["feedback_id"], "admin_response": "Thank you for the kind feedback!"},
    )
    assert any(
        n["event_type"] == "FEEDBACK_RESPONSE"
        and n["recipient"] == "aarav.mehta@example.com"
        for n in notif.sent_log
    )

    client.post(
        "/admin/escalations",
        data={
            "escalation_id": esc["escalation_id"],
            "status": "In Review",
            "priority": "High",
            "admin_notes": "Coordinating with tailor for priority finishing.",
        },
    )
    assert any(
        n["event_type"] == "ESCALATION_UPDATED"
        and n["recipient"] == "aarav.mehta@example.com"
        for n in notif.sent_log
    )


def test_http_500_triggers_admin_system_error_notification(app, client):
    app.config["TESTING"] = False
    app.config["PROPAGATE_EXCEPTIONS"] = False

    @app.route("/__boom_test__")
    def _boom():
        raise RuntimeError("Simulated internal failure")

    resp = client.get("/__boom_test__")
    assert resp.status_code == 500
    notif = app.extensions["notifications"]
    assert any(
        n["event_type"] == "ADMIN_SYSTEM_ERROR"
        and n["recipient"] == "admin@tailorbooking.local"
        for n in notif.sent_log
    )


def test_subject_sanitization_missing_recipients_and_retry_after_failure():
    # Subject sanitization: strips CRLF, non-ASCII, truncates to <= 99 chars
    fake_sns = MagicMock()
    fake_sns.publish.return_value = {"MessageId": "msg-san"}
    svc = NotificationService(
        enabled=True,
        topic_arn="arn:aws:sns:ap-south-1:123456789012:TestTopic",
        region_name="ap-south-1",
        admin_email="",
        sns_client=fake_sns,
    )
    dirty_subject = "Order\r\nUpdate \u2014 " + ("X" * 150)
    res = svc._record_and_send(
        event_type="ORDER_PROGRESS_UPDATED",
        recipient_role="customer",
        recipient_email="cust@example.com",
        subject=dirty_subject,
        message="Update body",
        order_id="TB-SUBJ-1",
    )
    sent_subject = fake_sns.publish.call_args.kwargs["Subject"]
    assert "\r" not in sent_subject and "\n" not in sent_subject
    assert sent_subject.isascii()
    assert len(sent_subject) <= 99
    assert res["status"] == "sent"

    # Missing recipient email skips safely without calling SNS
    call_count_before = fake_sns.publish.call_count
    skip = svc.send_booking_confirmation({"order_id": "TB-EMPTY", "customer_email": ""})
    assert skip["status"] == "skipped_no_recipient"
    assert fake_sns.publish.call_count == call_count_before

    # Missing admin_email skips admin notifications safely
    assert svc.notify_tailor_registered({"tailor_id": "TLR-X", "full_name": "X"}) == []
    assert svc.notify_system_error("Ctx", "Err") is None
    assert fake_sns.publish.call_count == call_count_before

    # Failed SNS publish must NOT block retry within the dedupe window
    fake_sns.publish.side_effect = ClientError(
        {"Error": {"Code": "Throttling", "Message": "Temporary failure"}}, "Publish"
    )
    attempt1 = svc.send_booking_confirmation(
        {"order_id": "TB-RETRY-1", "customer_name": "Retry User", "customer_email": "retry@example.com"}
    )
    assert attempt1["status"] == "failed"

    fake_sns.publish.side_effect = None
    fake_sns.publish.return_value = {"MessageId": "msg-retry-ok"}
    attempt2 = svc.send_booking_confirmation(
        {"order_id": "TB-RETRY-1", "customer_name": "Retry User", "customer_email": "retry@example.com"}
    )
    assert attempt2["status"] == "sent"

    # Subsequent identical call after success IS deduplicated
    attempt3 = svc.send_booking_confirmation(
        {"order_id": "TB-RETRY-1", "customer_name": "Retry User", "customer_email": "retry@example.com"}
    )
    assert attempt3["status"] == "skipped_duplicate"


def test_sent_log_is_bounded():
    svc = NotificationService(enabled=False, admin_email="admin@tailorbooking.local")
    for idx in range(550):
        svc._record_and_send(
            event_type="TEST_EVENT",
            recipient_role="customer",
            recipient_email=f"u{idx}@example.com",
            subject=f"Msg {idx}",
            message="Body",
            event_key=f"ev-{idx}",
        )
    assert len(svc.sent_log) == 500
    assert svc.sent_log[0]["recipient"] == "u50@example.com"
    assert svc.sent_log[-1]["recipient"] == "u549@example.com"


def test_api_notification_coverage_and_truthful_sns_message(app, client):
    # Enable mocked SNS to verify truthful topic_broadcast booking message
    fake_sns = MagicMock()
    fake_sns.publish.return_value = {"MessageId": "msg-api-1"}
    app.extensions["notifications"] = NotificationService(
        enabled=True,
        topic_arn="arn:aws:sns:ap-south-1:123456789012:TestTopic",
        region_name="ap-south-1",
        admin_email="admin@tailorbooking.local",
        sns_client=fake_sns,
        logger=app.logger,
    )
    notif = app.extensions["notifications"]
    today = date.today()

    # API customer registration
    reg = client.post(
        "/api/auth/register",
        json={
            "full_name": "API Customer",
            "email": "api.cust@example.com",
            "phone": "+91 91111 22222",
            "password": "Password123",
            "confirm_password": "Password123",
        },
    )
    assert reg.status_code == 201
    assert any(n["event_type"] == "CUSTOMER_REGISTERED" for n in notif.sent_log)
    assert any(n["event_type"] == "ADMIN_NEW_CUSTOMER" for n in notif.sent_log)

    # API booking creation verifies truthful topic_broadcast message
    booking = client.post(
        "/api/customer/orders",
        json={
            "service_type": "Tailored Trousers",
            "fabric_type": "Wool",
            "fabric_source": "Shop fabric",
            "garment_description": "Charcoal slim-fit trousers",
            "appointment_date": (today + timedelta(days=1)).isoformat(),
            "appointment_slot": "09:00 AM - 11:00 AM",
            "pickup_date": (today + timedelta(days=2)).isoformat(),
            "delivery_date": (today + timedelta(days=7)).isoformat(),
            "pickup_address": "12 MG Road, Bengaluru",
        },
    )
    assert booking.status_code == 201
    body = booking.get_json()
    assert body["notification"]["status"] == "sent"
    assert body["notification"]["delivery_scope"] == "topic_broadcast"
    assert "notification alert has been queued" in body["message"]
    assert "email has been sent" not in body["message"]
    oid = body["order"]["order_id"]

    # API feedback & escalation
    assert client.post(
        "/api/customer/feedback",
        json={"order_id": oid, "rating": 5, "comments": "Great API booking flow."},
    ).status_code == 201
    assert any(n["event_type"] == "ADMIN_NEW_FEEDBACK" for n in notif.sent_log)

    assert client.post(
        "/api/customer/escalations",
        json={
            "order_id": oid,
            "category": "Service Experience",
            "priority": "Low",
            "subject": "Quick inquiry",
            "description": "Checking if extra buttons are included with trousers.",
        },
    ).status_code == 201
    assert any(n["event_type"] == "ADMIN_NEW_ESCALATION" for n in notif.sent_log)

    # API admin assign, reassign, unassign, feedback response, escalation update
    client.post("/api/auth/logout")
    assert client.post(
        "/api/auth/login",
        json={"email": "admin@tailorbooking.local", "password": TEST_ADMIN_PW, "role": ROLE_ADMIN},
    ).status_code == 200

    assert client.patch(f"/api/admin/orders/{oid}", json={"tailor_id": "TLR-2001", "status": "Assigned"}).status_code == 200
    assert any(n["event_type"] == "TAILOR_ORDER_ASSIGNED" and n["recipient"] == "vikram.tailor@example.com" for n in notif.sent_log)
    assert client.patch(f"/api/admin/orders/{oid}", json={"tailor_id": "TLR-2002", "status": "Assigned"}).status_code == 200
    assert any(n["event_type"] == "TAILOR_ORDER_REASSIGNED" and n["recipient"] == "vikram.tailor@example.com" for n in notif.sent_log)
    assert client.patch(f"/api/admin/orders/{oid}", json={"tailor_id": "", "status": "Pending"}).status_code == 200
    assert any(n["event_type"] == "TAILOR_ORDER_UNASSIGNED" and n["recipient"] == "meera.tailor@example.com" for n in notif.sent_log)

    # API tailor progress-only update
    assert client.patch(f"/api/admin/orders/{oid}", json={"tailor_id": "TLR-2001", "status": "In Progress"}).status_code == 200
    client.post("/api/auth/logout")
    assert client.post(
        "/api/auth/login",
        json={"email": "vikram.tailor@example.com", "password": TEST_TAILOR_PW, "role": ROLE_TAILOR},
    ).status_code == 200
    assert client.patch(
        f"/api/tailor/orders/{oid}",
        json={"status": "In Progress", "progress_percent": 65, "progress_note": "Side seams completed."},
    ).status_code == 200
    assert any(n["event_type"] == "ORDER_PROGRESS_UPDATED" and n["order_id"] == oid for n in notif.sent_log)
