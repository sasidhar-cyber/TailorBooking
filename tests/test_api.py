"""REST API, CORS, CSRF, template wiring, and AWS compatibility tests."""

from __future__ import annotations

from datetime import date, timedelta
from unittest.mock import MagicMock

import pytest
from botocore.exceptions import ClientError

from app import create_app
from models.constants import APPROVAL_APPROVED, ROLE_ADMIN, ROLE_CUSTOMER, ROLE_TAILOR
from services.dynamodb_repository import DynamoDBRepository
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
            "CORS_ALLOWED_ORIGINS": ("https://frontend.tailorbooking.example",),
            "API_BASE_URL": "",
        },
    )


@pytest.fixture()
def client(app):
    return app.test_client()


def _api_login(client, email: str, password: str, role: str):
    return client.post(
        "/api/auth/login",
        json={"email": email, "password": password, "role": role},
    )


def test_config_defaults_match_existing_aws_tables(monkeypatch):
    for var in (
        "DYNAMODB_TABLE_PREFIX",
        "DYNAMODB_CUSTOMERS_TABLE",
        "DYNAMODB_TAILORS_TABLE",
        "DYNAMODB_ORDERS_TABLE",
        "DYNAMODB_FEEDBACK_TABLE",
        "DYNAMODB_ESCALATIONS_TABLE",
    ):
        monkeypatch.delenv(var, raising=False)
    import importlib
    import config

    importlib.reload(config)
    cfg = config.BaseConfig
    assert cfg.AWS_REGION == "ap-south-1"
    assert cfg.DYNAMODB_CUSTOMERS_TABLE == "Customers"
    assert cfg.DYNAMODB_TAILORS_TABLE == "Tailors"
    assert cfg.DYNAMODB_ORDERS_TABLE == "Orders"
    assert cfg.DYNAMODB_FEEDBACK_TABLE == "Feedback"
    assert cfg.DYNAMODB_ESCALATIONS_TABLE == "Escalations"


def test_api_health_catalog_and_public_tailors(client):
    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.get_json()["status"] == "ok"
    assert health.get_json()["region"] == "ap-south-1"

    services = client.get("/api/services")
    assert services.status_code == 200
    data = services.get_json()
    assert len(data["services"]) >= 1
    assert len(data["time_slots"]) >= 1
    assert len(data["measurement_fields"]) == 13

    pub_tailors = client.get("/api/tailors/public")
    assert pub_tailors.status_code == 200
    tailors = pub_tailors.get_json()["tailors"]
    assert len(tailors) == 2  # only approved tailors
    for t in tailors:
        assert "password_hash" not in t
        assert "email" not in t
        assert "phone" not in t


def test_api_json_errors_and_unauthenticated_guards(client):
    assert client.get("/api/auth/me").status_code == 401
    assert client.get("/api/customer/dashboard").status_code == 401
    assert client.get("/api/tailor/dashboard").status_code == 401
    assert client.get("/api/admin/dashboard").status_code == 401

    missing = client.get("/api/does-not-exist")
    assert missing.status_code == 404
    assert "error" in missing.get_json()


def test_api_cors_strict_origin_allowlist(client):
    # Allowed origin preflight
    preflight = client.options(
        "/api/services",
        headers={
            "Origin": "https://frontend.tailorbooking.example",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert preflight.status_code == 204
    assert preflight.headers.get("Access-Control-Allow-Origin") == "https://frontend.tailorbooking.example"
    assert preflight.headers.get("Access-Control-Allow-Credentials") == "true"

    # Allowed origin GET
    allowed = client.get(
        "/api/health",
        headers={"Origin": "https://frontend.tailorbooking.example"},
    )
    assert allowed.headers.get("Access-Control-Allow-Origin") == "https://frontend.tailorbooking.example"
    assert "Origin" in allowed.headers.get("Vary", "")

    # Disallowed origin gets no CORS grant
    blocked = client.get("/api/health", headers={"Origin": "https://evil.example"})
    assert "Access-Control-Allow-Origin" not in blocked.headers


def test_api_csrf_protection_enforced():
    csrf_app = create_app(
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
    c = csrf_app.test_client()

    # Missing CSRF token rejected as JSON 400
    bad = c.post(
        "/api/auth/login",
        json={"email": "aarav.mehta@example.com", "password": TEST_CUST_PW, "role": ROLE_CUSTOMER},
    )
    assert bad.status_code == 400
    assert "CSRF" in bad.get_json()["error"]

    # Fetch CSRF token and retry with X-CSRFToken header
    token = c.get("/api/auth/csrf").get_json()["csrf_token"]
    ok = c.post(
        "/api/auth/login",
        json={"email": "aarav.mehta@example.com", "password": TEST_CUST_PW, "role": ROLE_CUSTOMER},
        headers={"X-CSRFToken": token},
    )
    assert ok.status_code == 200
    assert ok.get_json()["user"]["role"] == ROLE_CUSTOMER


def test_api_customer_full_lifecycle(app, client):
    # Register
    reg = client.post(
        "/api/auth/register",
        json={
            "full_name": "Ananya Rao",
            "email": "ananya.rao@example.com",
            "phone": "+91 98111 22334",
            "address": "18 Park Avenue",
            "city": "Chennai",
            "postal_code": "600001",
            "password": "Password123",
            "confirm_password": "Password123",
        },
    )
    assert reg.status_code == 201
    assert "password_hash" not in reg.get_json()["customer"]

    # Duplicate email returns 409
    dup = client.post(
        "/api/auth/register",
        json={
            "full_name": "Ananya Duplicate",
            "email": "ananya.rao@example.com",
            "phone": "+91 98111 22334",
            "password": "Password123",
            "confirm_password": "Password123",
        },
    )
    assert dup.status_code == 409

    # Profile GET + PUT
    assert client.get("/api/customer/profile").status_code == 200
    prof = client.put(
        "/api/customer/profile",
        json={
            "full_name": "Ananya K. Rao",
            "phone": "+91 98111 22334",
            "address": "20 Park Avenue",
            "city": "Chennai",
            "postal_code": "600001",
        },
    )
    assert prof.status_code == 200
    assert prof.get_json()["customer"]["full_name"] == "Ananya K. Rao"
    assert "password_hash" not in prof.get_json()["customer"]

    # Measurements PUT validation + save
    bad_meas = client.put(
        "/api/customer/measurements",
        json={"measurement_unit": "inches", "chest": "-5"},
    )
    assert bad_meas.status_code == 400
    meas = client.put(
        "/api/customer/measurements",
        json={
            "measurement_unit": "cm",
            "chest": "92",
            "waist": "74",
            "measurement_notes": "Relaxed sleeve",
        },
    )
    assert meas.status_code == 200
    assert meas.get_json()["measurements"]["chest"] == "92.0"

    # Booking + SNS notification
    today = date.today()
    booking = client.post(
        "/api/customer/orders",
        json={
            "service_type": "Tailored Trousers",
            "fabric_type": "Wool Blend",
            "garment_description": "Charcoal flat-front tailored trousers",
            "appointment_date": (today + timedelta(days=1)).isoformat(),
            "appointment_slot": "09:00 AM - 11:00 AM",
            "pickup_date": (today + timedelta(days=2)).isoformat(),
            "delivery_date": (today + timedelta(days=7)).isoformat(),
            "pickup_address": "20 Park Avenue, Chennai 600001",
            "special_instructions": "Side adjusters",
        },
    )
    assert booking.status_code == 201
    order_id = booking.get_json()["order"]["order_id"]
    assert booking.get_json()["notification"]["status"] == "simulated"

    # Orders, detail, appointments, dashboard
    assert client.get("/api/customer/orders").get_json()["count"] == 1
    assert client.get(f"/api/customer/orders/{order_id}").status_code == 200
    assert client.get("/api/customer/orders/TB-2026-1001").status_code == 404  # other customer's order
    appts = client.get("/api/customer/appointments")
    assert appts.status_code == 200
    assert appts.get_json()["appointments"][0]["order_id"] == order_id
    dash = client.get("/api/customer/dashboard")
    assert dash.status_code == 200
    assert dash.get_json()["metrics"]["total_orders"] == 1

    # Feedback & escalations
    fb = client.post(
        "/api/customer/feedback",
        json={"order_id": order_id, "rating": 5, "comments": "Clear booking process."},
    )
    assert fb.status_code == 201
    esc = client.post(
        "/api/customer/escalations",
        json={
            "order_id": order_id,
            "category": "Pickup Scheduling Issue",
            "priority": "Medium",
            "subject": "Morning pickup confirmation",
            "description": "Please call 15 minutes before arriving at the gate.",
        },
    )
    assert esc.status_code == 201
    assert client.get("/api/customer/feedback").get_json()["count"] == 1
    assert client.get("/api/customer/escalations").get_json()["count"] == 1

    # Cross-role access blocked with JSON 403
    assert client.get("/api/tailor/dashboard").status_code == 403
    assert client.get("/api/admin/dashboard").status_code == 403


def test_api_admin_and_tailor_operations(app, client):
    # Pending tailor blocked from login
    pending = _api_login(client, "rohan.tailor@example.com", TEST_TAILOR_PW, ROLE_TAILOR)
    assert pending.status_code == 403

    # New tailor registration
    reg_t = client.post(
        "/api/auth/register/tailor",
        json={
            "full_name": "Dev Patel",
            "email": "dev.tailor@example.com",
            "phone": "+91 90099 88776",
            "specialty": "Bespoke Suits",
            "experience_years": 8,
            "shop_address": "Studio 7, Jaipur",
            "bio": "Structured ceremonial suits.",
            "password": "TailorPass99",
            "confirm_password": "TailorPass99",
        },
    )
    assert reg_t.status_code == 201
    assert "password_hash" not in reg_t.get_json()["tailor"]
    dev_id = reg_t.get_json()["tailor"]["tailor_id"]

    # Admin login & operations
    assert _api_login(client, "admin@tailorbooking.local", TEST_ADMIN_PW, ROLE_ADMIN).status_code == 200
    assert client.get("/api/admin/dashboard").status_code == 200
    cust_resp = client.get("/api/admin/customers").get_json()
    assert all("password_hash" not in c for c in cust_resp["customers"])
    tailors_resp = client.get("/api/admin/tailors?status=pending").get_json()
    assert any(t["tailor_id"] == dev_id for t in tailors_resp["tailors"])
    assert all("password_hash" not in t for t in tailors_resp["tailors"])

    # Approve Rohan, update profile, reject Dev
    assert client.post("/api/admin/tailors/TLR-2003/decision", json={"action": "approve"}).status_code == 200
    assert app.extensions["repository"].get_tailor_by_id("TLR-2003")["approval_status"] == APPROVAL_APPROVED
    upd_t = client.patch(
        "/api/admin/tailors/TLR-2003",
        json={
            "specialty": "Express Alterations",
            "availability_status": "Busy",
            "experience_years": 7,
            "phone": "+91 90003 77889",
            "shop_address": "Madhapur",
            "bio": "Fast alterations.",
        },
    )
    assert upd_t.status_code == 200
    assert upd_t.get_json()["tailor"]["availability_status"] == "Busy"
    assert client.post(f"/api/admin/tailors/{dev_id}/decision", json={"action": "reject"}).status_code == 200

    # Assign order TB-2026-1004 to Rohan
    assign = client.patch(
        "/api/admin/orders/TB-2026-1004",
        json={"tailor_id": "TLR-2003", "status": "Assigned"},
    )
    assert assign.status_code == 200
    assert assign.get_json()["order"]["tailor_id"] == "TLR-2003"

    # Admin feedback response & escalation update
    assert client.patch(
        "/api/admin/feedback/FDB-3001",
        json={"admin_response": "Thank you for the wonderful review!"},
    ).status_code == 200
    assert client.patch(
        "/api/admin/escalations/ESC-4001",
        json={"status": "Resolved", "priority": "Medium", "admin_notes": "Slot moved."},
    ).status_code == 200

    # Logout & login as Rohan (Tailor)
    assert client.post("/api/auth/logout").status_code == 200
    assert client.get("/api/auth/me").status_code == 401
    assert _api_login(client, "rohan.tailor@example.com", TEST_TAILOR_PW, ROLE_TAILOR).status_code == 200
    assert client.get("/api/tailor/dashboard").status_code == 200
    assert client.get("/api/tailor/orders").get_json()["count"] == 1
    assert client.get("/api/tailor/orders/TB-2026-1004").status_code == 200
    assert client.get("/api/tailor/orders/TB-2026-1001").status_code == 404  # another tailor's order
    assert client.get("/api/tailor/schedule").status_code == 200

    upd_o = client.patch(
        "/api/tailor/orders/TB-2026-1004",
        json={"status": "Completed", "progress_percent": 100, "progress_note": "Delivered cleanly."},
    )
    assert upd_o.status_code == 200
    assert app.extensions["repository"].get_tailor_by_id("TLR-2003")["completed_orders"] == 1


def test_dynamodb_falls_back_to_scan_when_gsi_missing():
    mock_table = MagicMock()
    mock_table.query.side_effect = ClientError(
        {
            "Error": {
                "Code": "ValidationException",
                "Message": "The table does not have the specified index: email-index",
            }
        },
        "Query",
    )
    mock_table.scan.return_value = {
        "Items": [{"customer_id": "CUST-1", "email": "alice@example.com"}]
    }
    mock_resource = MagicMock()
    mock_resource.Table.return_value = mock_table

    repo = DynamoDBRepository(
        region_name="ap-south-1",
        table_names={
            "customers": "Customers",
            "tailors": "Tailors",
            "orders": "Orders",
            "feedback": "Feedback",
            "escalations": "Escalations",
        },
        dynamodb_resource=mock_resource,
    )

    first = repo.get_customer_by_email("alice@example.com")
    second = repo.get_customer_by_email("alice@example.com")
    assert first is not None and first["customer_id"] == "CUST-1"
    assert second is not None and second["customer_id"] == "CUST-1"
    # Second call skips the missing GSI query and goes straight to filtered scan
    assert mock_table.query.call_count == 1
    assert mock_table.scan.call_count == 2


def test_sns_uses_configured_confirmations_topic_arn():
    fake_sns = MagicMock()
    fake_sns.publish.return_value = {"MessageId": "msg-sns-001"}
    topic_arn = "arn:aws:sns:ap-south-1:123456789012:your-sns-topic-name"
    service = NotificationService(
        enabled=True,
        topic_arn=topic_arn,
        region_name="ap-south-1",
        sns_client=fake_sns,
    )
    res = service.send_booking_confirmation(
        {
            "order_id": "TB-2026-8888",
            "customer_name": "Customer",
            "customer_email": "customer@example.com",
            "service_type": "Custom Dress Shirt",
            "service_category": "Stitching",
            "appointment_date": "2026-12-25",
            "appointment_slot": "11:00 AM - 01:00 PM",
            "pickup_date": "2026-12-26",
            "delivery_date": "2026-12-30",
            "pickup_address": "Hyderabad",
            "estimated_price": 950,
            "status": "Pending",
        }
    )
    assert res["status"] == "sent"
    assert fake_sns.publish.call_args.kwargs["TopicArn"] == topic_arn


def test_frontend_templates_include_api_config_and_hooks(client):
    home = client.get("/").data.decode()
    assert 'name="csrf-token"' in home
    assert 'name="api-base-url"' in home
    assert "js/api-config.js" in home
    assert "js/api-client.js" in home

    login = client.get("/auth/login").data.decode()
    assert 'data-api-endpoint="/auth/login"' in login

    reg = client.get("/auth/register").data.decode()
    assert 'data-api-endpoint="/auth/register"' in reg

    reg_tailor = client.get("/auth/register/tailor").data.decode()
    assert 'data-api-endpoint="/auth/register/tailor"' in reg_tailor
