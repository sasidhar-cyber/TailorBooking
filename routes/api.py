"""RESTful JSON API blueprint for TailorBooking (/api/*).

Reuses the active repository adapter (LocalRepository locally, DynamoDBRepository
on AWS) and NotificationService (mock locally, Amazon SNS on AWS). All responses
strip sensitive fields such as password_hash, and all state-changing routes are
protected by Flask-WTF CSRF validation and session-based RBAC.
"""

from __future__ import annotations

import uuid
from datetime import date
from functools import wraps
from typing import Any, Callable

from botocore.exceptions import BotoCoreError, ClientError
from flask import Blueprint, current_app, jsonify, request, session, url_for
from flask_wtf.csrf import generate_csrf

from models.constants import (
    APPROVAL_APPROVED,
    APPROVAL_PENDING,
    APPROVAL_REJECTED,
    ESCALATION_CATEGORIES,
    ESCALATION_PRIORITIES,
    ESCALATION_STATUSES,
    MEASUREMENT_FIELDS,
    ORDER_STAGES,
    ORDER_STATUSES,
    ROLE_ADMIN,
    ROLE_CUSTOMER,
    ROLE_TAILOR,
    SERVICE_BY_NAME,
    SERVICE_CATALOG,
    STITCHING_PROGRESS_STEPS,
    TAILOR_SPECIALTIES,
    TIME_SLOTS,
)
from models.entities import Customer, Escalation, Feedback, Order, Tailor, utc_now_iso
from services.auth_service import (
    current_user,
    dashboard_url_for_role,
    hash_password,
    is_valid_email,
    is_valid_phone,
    login_user_session,
    logout_user_session,
    parse_iso_date,
    sanitize_text,
    validate_password_strength,
    verify_password,
)
from services.data_service import get_repo
from services.notification_service import get_notification_service

api_bp = Blueprint("api", __name__, url_prefix="/api")

TAILOR_ALLOWED_STATUSES = [
    "Assigned",
    "In Progress",
    "Ready for Fitting",
    "Ready for Delivery",
    "Completed",
]

SENSITIVE_KEYS = {"password_hash"}


def _strip_sensitive(record: dict[str, Any] | None) -> dict[str, Any] | None:
    if record is None:
        return None
    return {k: v for k, v in record.items() if k not in SENSITIVE_KEYS}


def _strip_list(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{k: v for k, v in rec.items() if k not in SENSITIVE_KEYS} for rec in records]


def _json_error(message: str, status: int, *, errors: list[str] | None = None) -> tuple[Any, int]:
    payload: dict[str, Any] = {"error": message}
    if errors:
        payload["errors"] = errors
    return jsonify(payload), status


def _get_payload() -> dict[str, Any]:
    if request.is_json:
        data = request.get_json(silent=True)
        return data if isinstance(data, dict) else {}
    return request.form.to_dict(flat=True)


def api_login_required(view: Callable[..., Any]) -> Callable[..., Any]:
    @wraps(view)
    def wrapped(*args: Any, **kwargs: Any) -> Any:
        if current_user() is None:
            return _json_error("Authentication required. Please sign in.", 401)
        return view(*args, **kwargs)

    return wrapped


def api_role_required(*allowed_roles: str) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    def decorator(view: Callable[..., Any]) -> Callable[..., Any]:
        @wraps(view)
        def wrapped(*args: Any, **kwargs: Any) -> Any:
            user = current_user()
            if user is None:
                return _json_error("Authentication required. Please sign in.", 401)
            if user["role"] not in allowed_roles:
                current_app.logger.warning(
                    "Unauthorized API role access: user=%s role=%s path=%s",
                    user["user_id"],
                    user["role"],
                    request.path,
                )
                return _json_error("You do not have permission to access this resource.", 403)
            return view(*args, **kwargs)

        return wrapped

    return decorator


@api_bp.errorhandler(BotoCoreError)
@api_bp.errorhandler(ClientError)
def handle_aws_error(exc: Exception) -> tuple[Any, int]:
    current_app.logger.error("AWS backend error on %s: %s", request.path, exc)
    return _json_error("Cloud storage service is temporarily unavailable.", 502)


# ---------------- Health & Public Catalog ----------------
@api_bp.route("/health", methods=["GET"])
def api_health() -> tuple[Any, int]:
    return (
        jsonify(
            {
                "status": "ok",
                "app": current_app.config.get("APP_NAME", "TailorBooking"),
                "backend": current_app.config.get("DATA_BACKEND", "local"),
                "region": current_app.config.get("AWS_REGION", "ap-south-1"),
                "sns_enabled": bool(current_app.config.get("SNS_ENABLED", False)),
            }
        ),
        200,
    )


@api_bp.route("/services", methods=["GET"])
def api_services() -> tuple[Any, int]:
    return (
        jsonify(
            {
                "services": SERVICE_CATALOG,
                "time_slots": TIME_SLOTS,
                "measurement_fields": MEASUREMENT_FIELDS,
                "specialties": TAILOR_SPECIALTIES,
                "order_statuses": ORDER_STATUSES,
                "order_stages": ORDER_STAGES,
                "progress_steps": STITCHING_PROGRESS_STEPS,
                "escalation_categories": ESCALATION_CATEGORIES,
                "escalation_priorities": ESCALATION_PRIORITIES,
                "escalation_statuses": ESCALATION_STATUSES,
            }
        ),
        200,
    )


@api_bp.route("/tailors/public", methods=["GET"])
def api_public_tailors() -> tuple[Any, int]:
    tailors = get_repo().list_tailors(approval_status=APPROVAL_APPROVED)
    public_fields = (
        "tailor_id",
        "full_name",
        "specialty",
        "experience_years",
        "bio",
        "availability_status",
        "rating",
        "completed_orders",
    )
    sanitized = [{k: t.get(k) for k in public_fields} for t in tailors]
    return jsonify({"tailors": sanitized, "count": len(sanitized)}), 200


# ---------------- Authentication ----------------
@api_bp.route("/auth/csrf", methods=["GET"])
def api_csrf_token() -> tuple[Any, int]:
    return jsonify({"csrf_token": generate_csrf()}), 200


@api_bp.route("/auth/me", methods=["GET"])
def api_me() -> tuple[Any, int]:
    user = current_user()
    if not user:
        return _json_error("Not authenticated.", 401)
    return (
        jsonify(
            {
                "user": user,
                "redirect_url": dashboard_url_for_role(user["role"]),
            }
        ),
        200,
    )


@api_bp.route("/auth/login", methods=["POST"])
def api_login() -> tuple[Any, int]:
    data = _get_payload()
    email = str(data.get("email") or "").strip().lower()
    password = str(data.get("password") or "")
    role = str(data.get("role") or ROLE_CUSTOMER).strip().lower()

    if role not in {ROLE_CUSTOMER, ROLE_TAILOR, ROLE_ADMIN}:
        return _json_error("Please select a valid account role.", 400)
    if not is_valid_email(email) or not password:
        return _json_error("Please enter a valid email address and password.", 400)

    repo = get_repo()

    if role == ROLE_ADMIN:
        admin = repo.get_admin_by_email(email)
        if not admin or not verify_password(admin.get("password_hash", ""), password):
            return _json_error("Invalid administrator credentials.", 401)
        user_id = admin.get("admin_id") or admin.get("customer_id", "ADM-001")
        full_name = admin.get("full_name", "Administrator")
        message = "Signed in to the Administrator Console."

    elif role == ROLE_TAILOR:
        tailor = repo.get_tailor_by_email(email)
        if not tailor or not verify_password(tailor.get("password_hash", ""), password):
            return _json_error("Invalid tailor email or password.", 401)
        if tailor.get("approval_status") == APPROVAL_PENDING:
            return _json_error(
                "Your tailor account is pending administrator approval. "
                "You will be able to sign in once approved.",
                403,
            )
        if tailor.get("approval_status") == APPROVAL_REJECTED:
            return _json_error(
                "Your tailor application was rejected. Please contact the administrator.",
                403,
            )
        user_id = tailor["tailor_id"]
        full_name = tailor["full_name"]
        message = f"Welcome back, {full_name}."

    else:
        customer = repo.get_customer_by_email(email)
        if (
            not customer
            or customer.get("role") == ROLE_ADMIN
            or not verify_password(customer.get("password_hash", ""), password)
        ):
            return _json_error("Invalid customer email or password.", 401)
        user_id = customer["customer_id"]
        full_name = customer["full_name"]
        message = f"Welcome back, {full_name}!"

    login_user_session(user_id=user_id, role=role, full_name=full_name, email=email)
    return (
        jsonify(
            {
                "message": message,
                "user": {
                    "user_id": user_id,
                    "role": role,
                    "full_name": full_name,
                    "email": email,
                },
                "redirect_url": dashboard_url_for_role(role),
            }
        ),
        200,
    )


@api_bp.route("/auth/register", methods=["POST"])
def api_register_customer() -> tuple[Any, int]:
    data = _get_payload()
    full_name = sanitize_text(str(data.get("full_name") or ""), 100)
    email = str(data.get("email") or "").strip().lower()
    phone = sanitize_text(str(data.get("phone") or ""), 25)
    address = sanitize_text(str(data.get("address") or ""), 200)
    city = sanitize_text(str(data.get("city") or ""), 60)
    postal_code = sanitize_text(str(data.get("postal_code") or ""), 20)
    password = str(data.get("password") or "")
    confirm_password = str(data.get("confirm_password") or "")

    errors: list[str] = []
    if len(full_name) < 2:
        errors.append("Please provide your full name.")
    if not is_valid_email(email):
        errors.append("Please provide a valid email address.")
    if not is_valid_phone(phone):
        errors.append("Please provide a valid phone number.")
    pw_error = validate_password_strength(password)
    if pw_error:
        errors.append(pw_error)
    if password != confirm_password:
        errors.append("Passwords do not match.")

    if errors:
        return _json_error(errors[0], 400, errors=errors)

    repo = get_repo()
    if repo.get_customer_by_email(email) or repo.get_admin_by_email(email):
        return _json_error("An account with this email already exists.", 409)

    customer = Customer(
        customer_id=f"CUST-{uuid.uuid4().hex[:8].upper()}",
        full_name=full_name,
        email=email,
        password_hash=hash_password(password),
        phone=phone,
        address=address,
        city=city,
        postal_code=postal_code,
    )
    saved = repo.save_customer(customer.to_dict())
    get_notification_service().notify_customer_registered(saved)
    login_user_session(
        user_id=customer.customer_id,
        role=ROLE_CUSTOMER,
        full_name=customer.full_name,
        email=customer.email,
    )
    return (
        jsonify(
            {
                "message": "Account created successfully! Start by saving your measurements or booking a service.",
                "customer": _strip_sensitive(saved),
                "redirect_url": url_for("customer.dashboard"),
            }
        ),
        201,
    )


@api_bp.route("/auth/register/tailor", methods=["POST"])
def api_register_tailor() -> tuple[Any, int]:
    data = _get_payload()
    full_name = sanitize_text(str(data.get("full_name") or ""), 100)
    email = str(data.get("email") or "").strip().lower()
    phone = sanitize_text(str(data.get("phone") or ""), 25)
    specialty = sanitize_text(str(data.get("specialty") or ""), 80)
    experience_raw = str(data.get("experience_years") if data.get("experience_years") is not None else "0").strip()
    shop_address = sanitize_text(str(data.get("shop_address") or ""), 200)
    bio = sanitize_text(str(data.get("bio") or ""), 400)
    password = str(data.get("password") or "")
    confirm_password = str(data.get("confirm_password") or "")

    errors: list[str] = []
    if len(full_name) < 2:
        errors.append("Please enter your full name.")
    if not is_valid_email(email):
        errors.append("Please enter a valid email address.")
    if not is_valid_phone(phone):
        errors.append("Please enter a valid phone number.")
    if specialty not in TAILOR_SPECIALTIES:
        errors.append("Please select a valid tailoring specialty.")
    try:
        experience_years = int(experience_raw)
        if experience_years < 0 or experience_years > 60:
            errors.append("Years of experience must be between 0 and 60.")
    except ValueError:
        experience_years = 0
        errors.append("Years of experience must be a valid number.")
    pw_error = validate_password_strength(password)
    if pw_error:
        errors.append(pw_error)
    if password != confirm_password:
        errors.append("Passwords do not match.")

    if errors:
        return _json_error(errors[0], 400, errors=errors)

    repo = get_repo()
    if repo.get_tailor_by_email(email):
        return _json_error("A tailor application with this email already exists.", 409)

    tailor = Tailor(
        tailor_id=f"TLR-{uuid.uuid4().hex[:8].upper()}",
        full_name=full_name,
        email=email,
        password_hash=hash_password(password),
        phone=phone,
        specialty=specialty,
        experience_years=experience_years,
        shop_address=shop_address,
        bio=bio,
        approval_status=APPROVAL_PENDING,
        availability_status="Unavailable",
    )
    saved = repo.save_tailor(tailor.to_dict())
    get_notification_service().notify_tailor_registered(saved)
    return (
        jsonify(
            {
                "message": "Tailor application submitted! An administrator will review and approve your profile shortly.",
                "tailor": _strip_sensitive(saved),
                "redirect_url": url_for("auth.login", role=ROLE_TAILOR),
            }
        ),
        201,
    )


@api_bp.route("/auth/logout", methods=["POST"])
def api_logout() -> tuple[Any, int]:
    logout_user_session()
    return (
        jsonify(
            {
                "message": "You have been signed out securely.",
                "redirect_url": url_for("main.index"),
            }
        ),
        200,
    )


# ---------------- Customer Endpoints ----------------
def _require_customer_record() -> dict[str, Any] | None:
    user = current_user()
    if not user:
        return None
    return get_repo().get_customer_by_id(user["user_id"])


@api_bp.route("/customer/dashboard", methods=["GET"])
@api_role_required(ROLE_CUSTOMER)
def api_customer_dashboard() -> tuple[Any, int]:
    customer = _require_customer_record()
    if not customer:
        return _json_error("Customer profile not found.", 404)
    repo = get_repo()
    orders = repo.list_orders_by_customer(customer["customer_id"])
    escalations = repo.list_escalations_by_customer(customer["customer_id"])
    feedback_items = repo.list_feedback_by_customer(customer["customer_id"])
    filled = len([v for v in customer.get("measurements", {}).values() if str(v).strip()])
    return (
        jsonify(
            {
                "customer": _strip_sensitive(customer),
                "metrics": {
                    "total_orders": len(orders),
                    "active_orders": len([o for o in orders if o.get("status") not in {"Completed", "Cancelled"}]),
                    "completed_orders": len([o for o in orders if o.get("status") == "Completed"]),
                    "open_escalations": len([e for e in escalations if e.get("status") not in {"Resolved", "Closed"}]),
                    "feedback_count": len(feedback_items),
                    "measurement_completeness": int((filled / len(MEASUREMENT_FIELDS)) * 100),
                },
                "recent_orders": orders[:5],
            }
        ),
        200,
    )


@api_bp.route("/customer/profile", methods=["GET", "PUT", "PATCH"])
@api_role_required(ROLE_CUSTOMER)
def api_customer_profile() -> tuple[Any, int]:
    customer = _require_customer_record()
    if not customer:
        return _json_error("Customer profile not found.", 404)

    if request.method == "GET":
        return jsonify({"customer": _strip_sensitive(customer)}), 200

    data = _get_payload()
    full_name = sanitize_text(str(data.get("full_name", customer.get("full_name", ""))), 100)
    phone = sanitize_text(str(data.get("phone", customer.get("phone", ""))), 25)
    address = sanitize_text(str(data.get("address", customer.get("address", ""))), 200)
    city = sanitize_text(str(data.get("city", customer.get("city", ""))), 60)
    postal_code = sanitize_text(str(data.get("postal_code", customer.get("postal_code", ""))), 20)

    if len(full_name) < 2:
        return _json_error("Full name must be at least 2 characters.", 400)
    if not is_valid_phone(phone):
        return _json_error("Please provide a valid phone number.", 400)

    updated = get_repo().update_customer(
        customer["customer_id"],
        {
            "full_name": full_name,
            "phone": phone,
            "address": address,
            "city": city,
            "postal_code": postal_code,
        },
    )
    session["full_name"] = full_name
    return (
        jsonify(
            {
                "message": "Your profile has been updated.",
                "customer": _strip_sensitive(updated),
            }
        ),
        200,
    )


@api_bp.route("/customer/measurements", methods=["GET", "PUT", "PATCH"])
@api_role_required(ROLE_CUSTOMER)
def api_customer_measurements() -> tuple[Any, int]:
    customer = _require_customer_record()
    if not customer:
        return _json_error("Customer profile not found.", 404)

    if request.method == "GET":
        return (
            jsonify(
                {
                    "measurements": customer.get("measurements", {}),
                    "measurement_unit": customer.get("measurement_unit", "inches"),
                    "measurement_notes": customer.get("measurement_notes", ""),
                    "measurements_updated_at": customer.get("measurements_updated_at", ""),
                    "fields": MEASUREMENT_FIELDS,
                }
            ),
            200,
        )

    data = _get_payload()
    unit = str(data.get("measurement_unit") or "inches").strip().lower()
    if unit not in {"inches", "cm"}:
        return _json_error("Measurement unit must be 'inches' or 'cm'.", 400)

    notes = sanitize_text(str(data.get("measurement_notes") or ""), 400)
    nested = data.get("measurements")
    source = nested if isinstance(nested, dict) else data

    values: dict[str, str] = {}
    invalid_fields: list[str] = []
    for field in MEASUREMENT_FIELDS:
        raw_val = source.get(field["key"])
        raw = str(raw_val).strip() if raw_val is not None else ""
        if not raw:
            continue
        try:
            num = float(raw)
            if num <= 0 or num > 250:
                invalid_fields.append(field["label"])
            else:
                values[field["key"]] = f"{num:.1f}"
        except ValueError:
            invalid_fields.append(field["label"])

    if invalid_fields:
        return _json_error(
            "Please enter valid positive numbers for: " + ", ".join(invalid_fields),
            400,
            errors=invalid_fields,
        )

    today_iso = date.today().isoformat()
    updated = get_repo().update_customer(
        customer["customer_id"],
        {
            "measurements": values,
            "measurement_unit": unit,
            "measurement_notes": notes,
            "measurements_updated_at": today_iso,
        },
    )
    if updated:
        repo = get_repo()
        active_orders = [
            o
            for o in repo.list_orders_by_customer(customer["customer_id"])
            if o.get("status") not in {"Completed", "Cancelled"} and o.get("tailor_id")
        ]
        tailors_by_id: dict[str, dict[str, Any]] = {}
        for order in active_orders:
            tid = order.get("tailor_id", "")
            if tid and tid not in tailors_by_id:
                t_rec = repo.get_tailor_by_id(tid)
                if t_rec:
                    tailors_by_id[tid] = t_rec
        get_notification_service().notify_measurements_updated(
            updated,
            active_orders=active_orders,
            tailors_by_id=tailors_by_id,
        )
    return (
        jsonify(
            {
                "message": "Body measurements saved successfully.",
                "measurements": updated.get("measurements", {}) if updated else values,
                "measurement_unit": unit,
                "measurement_notes": notes,
                "measurements_updated_at": today_iso,
            }
        ),
        200,
    )


@api_bp.route("/customer/orders", methods=["GET", "POST"])
@api_role_required(ROLE_CUSTOMER)
def api_customer_orders() -> tuple[Any, int]:
    customer = _require_customer_record()
    if not customer:
        return _json_error("Customer profile not found.", 404)
    repo = get_repo()

    if request.method == "GET":
        status_filter = (request.args.get("status") or "").strip()
        all_orders = repo.list_orders_by_customer(customer["customer_id"])
        filtered = (
            [o for o in all_orders if o.get("status") == status_filter]
            if status_filter
            else all_orders
        )
        return jsonify({"orders": filtered, "count": len(filtered)}), 200

    data = _get_payload()
    service_type = sanitize_text(str(data.get("service_type") or ""), 100)
    garment_description = sanitize_text(str(data.get("garment_description") or ""), 400)
    fabric_type = sanitize_text(str(data.get("fabric_type") or ""), 80) or "Customer Provided"
    fabric_source = sanitize_text(str(data.get("fabric_source") or ""), 40) or "Customer's own fabric"
    appointment_date_raw = str(data.get("appointment_date") or "").strip()
    appointment_slot = sanitize_text(str(data.get("appointment_slot") or ""), 40)
    pickup_date_raw = str(data.get("pickup_date") or "").strip()
    delivery_date_raw = str(data.get("delivery_date") or "").strip()
    pickup_address = sanitize_text(str(data.get("pickup_address") or ""), 250)
    special_instructions = sanitize_text(str(data.get("special_instructions") or ""), 400)

    service = SERVICE_BY_NAME.get(service_type)
    appt_date = parse_iso_date(appointment_date_raw)
    pickup_date = parse_iso_date(pickup_date_raw)
    delivery_date = parse_iso_date(delivery_date_raw)
    today = date.today()

    errors: list[str] = []
    if not service:
        errors.append("Please select a valid tailoring service.")
    if fabric_source not in {"Customer's own fabric", "Shop fabric"}:
        errors.append("Please select a valid fabric arrangement.")
    if len(garment_description) < 5:
        errors.append("Please briefly describe the garment or alteration needed.")
    if not appt_date or appt_date < today:
        errors.append("Appointment date must be today or a future date.")
    if appointment_slot not in TIME_SLOTS:
        errors.append("Please select a valid appointment time slot.")
    if not pickup_date or pickup_date < today:
        errors.append("Pickup date must be today or a future date.")
    if not delivery_date or (pickup_date and delivery_date < pickup_date):
        errors.append("Delivery date must be on or after the pickup date.")
    if len(pickup_address) < 5:
        errors.append("Please enter a valid pickup/delivery address.")

    if errors:
        return _json_error(errors[0], 400, errors=errors)

    assert service is not None
    assert appt_date is not None and pickup_date is not None and delivery_date is not None

    order_id = f"TB-{date.today().year}-{uuid.uuid4().hex[:6].upper()}"
    now = utc_now_iso()
    order = Order(
        order_id=order_id,
        customer_id=customer["customer_id"],
        customer_name=customer["full_name"],
        customer_email=customer["email"],
        service_type=service["name"],
        service_category=service["category"],
        garment_description=garment_description,
        fabric_type=fabric_type,
        fabric_source=fabric_source,
        appointment_date=appt_date.isoformat(),
        appointment_slot=appointment_slot,
        pickup_date=pickup_date.isoformat(),
        delivery_date=delivery_date.isoformat(),
        pickup_address=pickup_address,
        estimated_price=float(service["base_price"]),
        status="Pending",
        progress_percent=10,
        progress_note="Order placed and awaiting administrator confirmation.",
        tailor_id="",
        tailor_name="",
        measurement_snapshot=customer.get("measurements", {}),
        special_instructions=special_instructions,
        status_history=[
            {
                "status": "Pending",
                "note": "Order booked by customer.",
                "updated_by": customer["full_name"],
                "timestamp": now,
            }
        ],
        created_at=now,
        updated_at=now,
    )
    saved = repo.save_order(order.to_dict())
    notif, _admin_notifs = get_notification_service().notify_booking_created(saved)
    if notif.get("status") == "sent":
        if notif.get("delivery_scope") in {"direct_email", "recipient_isolated_email"}:
            message = f"Booking {order_id} confirmed successfully! A confirmation email has been sent to your registered email address."
        else:
            message = f"Booking {order_id} confirmed successfully! A booking notification alert has been queued."
    elif notif.get("status") == "pending_confirmation":
        message = (
            f"Booking {order_id} created! Please check your email inbox and confirm your TailorBooking "
            "notification subscription to receive booking emails."
        )
    elif notif.get("status") == "simulated":
        message = f"Booking {order_id} created successfully! Your confirmation details are available in your account."
    else:
        message = f"Booking {order_id} created, though sending the confirmation notification encountered an issue."

    return (
        jsonify(
            {
                "message": message,
                "order": saved,
                "notification": {
                    "status": notif.get("status"),
                    "channel": notif.get("channel"),
                    "delivery_scope": notif.get("delivery_scope"),
                    "message_id": notif.get("message_id"),
                },
                "redirect_url": url_for("customer.order_detail", order_id=order_id),
            }
        ),
        201,
    )


@api_bp.route("/customer/orders/<order_id>", methods=["GET", "PATCH", "PUT"])
@api_role_required(ROLE_CUSTOMER)
def api_customer_order_detail(order_id: str) -> tuple[Any, int]:
    customer = _require_customer_record()
    if not customer:
        return _json_error("Customer profile not found.", 404)
    repo = get_repo()
    order = repo.get_order_by_id(order_id)
    if not order or order.get("customer_id") != customer["customer_id"]:
        return _json_error("Order not found.", 404)
    if request.method == "GET":
        feedback_items = repo.list_feedback_by_order(order_id)
        return jsonify({"order": order, "feedback": feedback_items, "stages": ORDER_STAGES}), 200

    if order.get("status") not in {"Pending", "Confirmed", "Assigned"}:
        return _json_error("This order can no longer be modified because work has already progressed.", 400)

    data = _get_payload()
    fabric_type = sanitize_text(str(data.get("fabric_type", order.get("fabric_type", "Customer Provided"))), 80) or "Customer Provided"
    fabric_source = sanitize_text(str(data.get("fabric_source", order.get("fabric_source", "Customer's own fabric"))), 40) or "Customer's own fabric"
    appointment_date_raw = str(data.get("appointment_date", order.get("appointment_date", "")) or "").strip()
    appointment_slot = sanitize_text(str(data.get("appointment_slot", order.get("appointment_slot", ""))), 40)
    pickup_date_raw = str(data.get("pickup_date", order.get("pickup_date", "")) or "").strip()
    delivery_date_raw = str(data.get("delivery_date", order.get("delivery_date", "")) or "").strip()
    pickup_address = sanitize_text(str(data.get("pickup_address", order.get("pickup_address", ""))), 250)
    special_instructions = sanitize_text(str(data.get("special_instructions", order.get("special_instructions", ""))), 400)

    appt_date = parse_iso_date(appointment_date_raw)
    pickup_date = parse_iso_date(pickup_date_raw)
    delivery_date = parse_iso_date(delivery_date_raw)
    today = date.today()

    errors: list[str] = []
    if fabric_source not in {"Customer's own fabric", "Shop fabric"}:
        errors.append("Please select a valid fabric arrangement.")
    if not appt_date or appt_date < today:
        errors.append("Appointment date must be today or a future date.")
    if appointment_slot not in TIME_SLOTS:
        errors.append("Please select a valid appointment time slot.")
    if not pickup_date or pickup_date < today:
        errors.append("Pickup date must be today or a future date.")
    if not delivery_date or (pickup_date and delivery_date < pickup_date):
        errors.append("Delivery date must be on or after the pickup date.")
    if len(pickup_address) < 5:
        errors.append("Please enter a valid pickup/delivery address.")
    if errors:
        return _json_error(errors[0], 400, errors=errors)

    assert appt_date is not None and pickup_date is not None and delivery_date is not None
    candidates = {
        "fabric_type": ("Fabric type", fabric_type),
        "fabric_source": ("Fabric arrangement", fabric_source),
        "appointment_date": ("Appointment date", appt_date.isoformat()),
        "appointment_slot": ("Appointment slot", appointment_slot),
        "pickup_date": ("Pickup date", pickup_date.isoformat()),
        "delivery_date": ("Delivery date", delivery_date.isoformat()),
        "pickup_address": ("Pickup address", pickup_address),
        "special_instructions": ("Special instructions", special_instructions),
    }
    updates: dict[str, Any] = {}
    changes: list[str] = []
    for key, (label, new_val) in candidates.items():
        old_val = order.get(key, "")
        if str(old_val) != str(new_val):
            updates[key] = new_val
            changes.append(f"{label}: '{old_val or 'Not set'}' -> '{new_val or 'Not set'}'")

    if not updates:
        return jsonify({"message": "No changes were detected on your booking.", "order": order}), 200

    history = list(order.get("status_history") or [])
    history.append(
        {
            "status": order.get("status", "Pending"),
            "note": "Booking details updated: " + "; ".join(changes),
            "updated_by": customer["full_name"],
            "timestamp": utc_now_iso(),
        }
    )
    updates["status_history"] = history
    updated = repo.update_order(order_id, updates)
    if updated:
        tailor = repo.get_tailor_by_id(updated["tailor_id"]) if updated.get("tailor_id") else None
        get_notification_service().notify_booking_updated(
            updated,
            changes=changes,
            actor=customer["full_name"],
            tailor=tailor,
        )
    return jsonify({"message": f"Booking {order_id} updated successfully.", "order": updated}), 200


@api_bp.route("/customer/orders/<order_id>/cancel", methods=["POST"])
@api_role_required(ROLE_CUSTOMER)
def api_customer_cancel_order(order_id: str) -> tuple[Any, int]:
    customer = _require_customer_record()
    if not customer:
        return _json_error("Customer profile not found.", 404)
    repo = get_repo()
    order = repo.get_order_by_id(order_id)
    if not order or order.get("customer_id") != customer["customer_id"]:
        return _json_error("Order not found.", 404)
    if order.get("status") not in {"Pending", "Confirmed", "Assigned"}:
        return _json_error("Only pending, confirmed, or newly assigned bookings can be cancelled online.", 400)

    reason = sanitize_text(str(_get_payload().get("cancel_reason") or ""), 250) or "Cancelled by customer."
    prev_status = order.get("status", "Pending")
    history = list(order.get("status_history") or [])
    history.append(
        {
            "status": "Cancelled",
            "note": f"Booking cancelled by customer. Reason: {reason}",
            "updated_by": customer["full_name"],
            "timestamp": utc_now_iso(),
        }
    )
    updated = repo.update_order(
        order_id,
        {
            "status": "Cancelled",
            "progress_note": f"Booking cancelled. Reason: {reason}",
            "status_history": history,
        },
    )
    if updated:
        tailor = repo.get_tailor_by_id(updated["tailor_id"]) if updated.get("tailor_id") else None
        get_notification_service().notify_order_status_changed(
            updated,
            prev_status=prev_status,
            new_status="Cancelled",
            actor=customer["full_name"],
            note=reason,
            tailor=tailor,
        )
    return jsonify({"message": f"Booking {order_id} has been cancelled.", "order": updated}), 200


@api_bp.route("/customer/appointments", methods=["GET"])
@api_role_required(ROLE_CUSTOMER)
def api_customer_appointments() -> tuple[Any, int]:
    customer = _require_customer_record()
    if not customer:
        return _json_error("Customer profile not found.", 404)
    orders = get_repo().list_orders_by_customer(customer["customer_id"])
    appointments = [
        {
            "order_id": o.get("order_id"),
            "service_type": o.get("service_type"),
            "appointment_date": o.get("appointment_date"),
            "appointment_slot": o.get("appointment_slot"),
            "pickup_date": o.get("pickup_date"),
            "delivery_date": o.get("delivery_date"),
            "pickup_address": o.get("pickup_address"),
            "status": o.get("status"),
            "tailor_name": o.get("tailor_name", ""),
        }
        for o in orders
    ]
    appointments.sort(key=lambda x: x.get("appointment_date") or "9999-12-31")
    return jsonify({"appointments": appointments, "count": len(appointments)}), 200


@api_bp.route("/customer/feedback", methods=["GET", "POST"])
@api_role_required(ROLE_CUSTOMER)
def api_customer_feedback() -> tuple[Any, int]:
    customer = _require_customer_record()
    if not customer:
        return _json_error("Customer profile not found.", 404)
    repo = get_repo()

    if request.method == "GET":
        items = repo.list_feedback_by_customer(customer["customer_id"])
        return jsonify({"feedback": items, "count": len(items)}), 200

    data = _get_payload()
    order_id = sanitize_text(str(data.get("order_id") or ""), 40)
    comments = sanitize_text(str(data.get("comments") or ""), 600)
    try:
        rating = int(str(data.get("rating") or "0").strip())
    except ValueError:
        rating = 0

    order = repo.get_order_by_id(order_id)
    if not order or order.get("customer_id") != customer["customer_id"]:
        return _json_error("Please select one of your valid orders.", 400)
    if rating < 1 or rating > 5:
        return _json_error("Rating must be between 1 and 5 stars.", 400)
    if len(comments) < 5:
        return _json_error("Please share a short comment about your experience.", 400)

    item = Feedback(
        feedback_id=f"FDB-{uuid.uuid4().hex[:8].upper()}",
        order_id=order["order_id"],
        customer_id=customer["customer_id"],
        customer_name=customer["full_name"],
        tailor_id=order.get("tailor_id", ""),
        tailor_name=order.get("tailor_name") or "Unassigned",
        rating=rating,
        comments=comments,
    )
    saved = repo.save_feedback(item.to_dict())
    get_notification_service().notify_feedback_submitted(saved)
    return jsonify({"message": "Thank you! Your feedback has been submitted.", "feedback": saved}), 201


@api_bp.route("/customer/escalations", methods=["GET", "POST"])
@api_role_required(ROLE_CUSTOMER)
def api_customer_escalations() -> tuple[Any, int]:
    customer = _require_customer_record()
    if not customer:
        return _json_error("Customer profile not found.", 404)
    repo = get_repo()

    if request.method == "GET":
        items = repo.list_escalations_by_customer(customer["customer_id"])
        return jsonify({"escalations": items, "count": len(items)}), 200

    data = _get_payload()
    order_id = sanitize_text(str(data.get("order_id") or ""), 40)
    category = sanitize_text(str(data.get("category") or ""), 80)
    priority = sanitize_text(str(data.get("priority") or ""), 20)
    subject = sanitize_text(str(data.get("subject") or ""), 120)
    description = sanitize_text(str(data.get("description") or ""), 800)

    errors: list[str] = []
    if order_id:
        order = repo.get_order_by_id(order_id)
        if not order or order.get("customer_id") != customer["customer_id"]:
            errors.append("Selected order was not found in your account.")
    if category not in ESCALATION_CATEGORIES:
        errors.append("Please choose a valid complaint category.")
    if priority not in ESCALATION_PRIORITIES:
        errors.append("Please choose a valid priority level.")
    if len(subject) < 4:
        errors.append("Please enter a concise subject line.")
    if len(description) < 10:
        errors.append("Please describe your issue in at least 10 characters.")

    if errors:
        return _json_error(errors[0], 400, errors=errors)

    esc = Escalation(
        escalation_id=f"ESC-{uuid.uuid4().hex[:8].upper()}",
        order_id=order_id or "GENERAL",
        customer_id=customer["customer_id"],
        customer_name=customer["full_name"],
        category=category,
        priority=priority,
        subject=subject,
        description=description,
        status="Open",
    )
    saved = repo.save_escalation(esc.to_dict())
    get_notification_service().notify_escalation_submitted(saved)
    return (
        jsonify(
            {
                "message": f"Complaint {esc.escalation_id} logged. Our admin team will review it shortly.",
                "escalation": saved,
            }
        ),
        201,
    )


# ---------------- Tailor Endpoints ----------------
def _require_tailor_record() -> dict[str, Any] | None:
    user = current_user()
    if not user:
        return None
    return get_repo().get_tailor_by_id(user["user_id"])


@api_bp.route("/tailor/dashboard", methods=["GET"])
@api_role_required(ROLE_TAILOR)
def api_tailor_dashboard() -> tuple[Any, int]:
    tailor = _require_tailor_record()
    if not tailor:
        return _json_error("Tailor profile not found.", 404)
    assigned = get_repo().list_orders_by_tailor(tailor["tailor_id"])
    active = [o for o in assigned if o.get("status") not in {"Completed", "Cancelled"}]
    today_iso = date.today().isoformat()
    upcoming = sorted(
        [o for o in active if o.get("pickup_date", "") >= today_iso],
        key=lambda x: x.get("pickup_date", "9999-12-31"),
    )[:4]
    return (
        jsonify(
            {
                "tailor": _strip_sensitive(tailor),
                "metrics": {
                    "total_assigned": len(assigned),
                    "active_count": len(active),
                    "in_progress_count": len([o for o in assigned if o.get("status") in {"In Progress", "Ready for Fitting"}]),
                    "ready_count": len([o for o in assigned if o.get("status") == "Ready for Delivery"]),
                    "completed_count": int(tailor.get("completed_orders", 0)),
                },
                "active_orders": active[:6],
                "upcoming_pickups": upcoming,
            }
        ),
        200,
    )


@api_bp.route("/tailor/orders", methods=["GET"])
@api_role_required(ROLE_TAILOR)
def api_tailor_orders() -> tuple[Any, int]:
    tailor = _require_tailor_record()
    if not tailor:
        return _json_error("Tailor profile not found.", 404)
    status_filter = (request.args.get("status") or "").strip()
    all_orders = get_repo().list_orders_by_tailor(tailor["tailor_id"])
    filtered = (
        [o for o in all_orders if o.get("status") == status_filter]
        if status_filter
        else all_orders
    )
    return jsonify({"orders": filtered, "count": len(filtered)}), 200


@api_bp.route("/tailor/orders/<order_id>", methods=["GET", "PATCH", "PUT"])
@api_role_required(ROLE_TAILOR)
def api_tailor_order_detail(order_id: str) -> tuple[Any, int]:
    tailor = _require_tailor_record()
    if not tailor:
        return _json_error("Tailor profile not found.", 404)
    repo = get_repo()
    order = repo.get_order_by_id(order_id)
    if not order or order.get("tailor_id") != tailor["tailor_id"]:
        return _json_error("Assigned order not found.", 404)

    if request.method == "GET":
        customer = repo.get_customer_by_id(order["customer_id"]) or {}
        measurements = order.get("measurement_snapshot") or customer.get("measurements") or {}
        return (
            jsonify(
                {
                    "order": order,
                    "measurements": measurements,
                    "measurement_unit": customer.get("measurement_unit", "inches"),
                    "measurement_notes": customer.get("measurement_notes", ""),
                    "customer_phone": customer.get("phone", ""),
                    "allowed_statuses": TAILOR_ALLOWED_STATUSES,
                }
            ),
            200,
        )

    if order.get("status") == "Cancelled":
        return _json_error("Cancelled orders cannot be modified.", 400)
    if order.get("status") == "Completed":
        return _json_error("Completed orders cannot be modified by tailors.", 400)

    data = _get_payload()
    new_status = sanitize_text(str(data.get("status") or ""), 40)
    progress_raw = str(data.get("progress_percent") if data.get("progress_percent") is not None else "").strip()
    progress_note = sanitize_text(str(data.get("progress_note") or ""), 400)
    delivery_date_raw = str(data.get("delivery_date") or "").strip()

    if new_status not in TAILOR_ALLOWED_STATUSES:
        return _json_error("Please select a valid order status.", 400)

    try:
        progress_percent = int(progress_raw)
        if progress_percent < 0 or progress_percent > 100:
            return _json_error("Progress percentage must be between 0 and 100.", 400)
    except ValueError:
        progress_percent = int(order.get("progress_percent", 0))

    if new_status == "Completed":
        progress_percent = 100

    updates: dict[str, Any] = {}
    schedule_changes: list[str] = []
    if delivery_date_raw and delivery_date_raw != order.get("delivery_date", ""):
        parsed_delivery = parse_iso_date(delivery_date_raw)
        pickup_ref = parse_iso_date(order.get("pickup_date", "")) or date.today()
        if not parsed_delivery or parsed_delivery < pickup_ref:
            return _json_error("Delivery date must be on or after the pickup date.", 400)
        updates["delivery_date"] = parsed_delivery.isoformat()
        schedule_changes.append(
            f"Delivery date: '{order.get('delivery_date', 'TBD')}' -> '{parsed_delivery.isoformat()}'"
        )

    prev_status = order.get("status", "Pending")
    prev_pct = int(order.get("progress_percent", 0))
    prev_note = order.get("progress_note", "")
    new_note = progress_note or prev_note
    status_changed = prev_status != new_status
    progress_changed = (prev_pct != progress_percent) or (prev_note != new_note)

    if not status_changed and not progress_changed and not schedule_changes:
        return jsonify({"message": "No changes were made to this order.", "order": order}), 200

    history = list(order.get("status_history") or [])
    note_text = progress_note or f"Progress updated to {progress_percent}%."
    if schedule_changes:
        note_text = f"{note_text} ({'; '.join(schedule_changes)})"
    history.append(
        {
            "status": new_status,
            "note": note_text,
            "updated_by": tailor["full_name"],
            "timestamp": utc_now_iso(),
        }
    )

    was_completed = prev_status == "Completed"
    already_counted = bool(order.get("completion_counted")) or was_completed
    if new_status == "Completed":
        updates["completion_counted"] = True
    updates.update(
        {
            "status": new_status,
            "progress_percent": progress_percent,
            "progress_note": new_note,
            "status_history": history,
        }
    )
    updated = repo.update_order(order_id, updates)
    if new_status == "Completed" and not already_counted:
        repo.update_tailor(
            tailor["tailor_id"],
            {"completed_orders": int(tailor.get("completed_orders", 0)) + 1},
        )
    if updated:
        notifier = get_notification_service()
        if status_changed or progress_changed:
            notifier.notify_order_status_changed(
                updated,
                prev_status=prev_status,
                new_status=new_status,
                actor=tailor["full_name"],
                note=note_text,
                tailor=tailor,
                schedule_changes=schedule_changes or None,
            )
        elif schedule_changes:
            notifier.notify_booking_updated(
                updated,
                changes=schedule_changes,
                actor=tailor["full_name"],
                tailor=tailor,
            )
    return (
        jsonify(
            {
                "message": f"Order {order_id} updated to '{new_status}' ({progress_percent}%).",
                "order": updated,
            }
        ),
        200,
    )


@api_bp.route("/tailor/schedule", methods=["GET"])
@api_role_required(ROLE_TAILOR)
def api_tailor_schedule() -> tuple[Any, int]:
    tailor = _require_tailor_record()
    if not tailor:
        return _json_error("Tailor profile not found.", 404)
    orders = [
        o
        for o in get_repo().list_orders_by_tailor(tailor["tailor_id"])
        if o.get("status") != "Cancelled"
    ]
    pickups = sorted(orders, key=lambda x: x.get("pickup_date", "9999-12-31"))
    deliveries = sorted(orders, key=lambda x: x.get("delivery_date", "9999-12-31"))
    return jsonify({"pickups": pickups, "deliveries": deliveries}), 200


# ---------------- Admin Endpoints ----------------
@api_bp.route("/admin/dashboard", methods=["GET"])
@api_role_required(ROLE_ADMIN)
def api_admin_dashboard() -> tuple[Any, int]:
    repo = get_repo()
    customers = [c for c in repo.list_customers() if c.get("role") != ROLE_ADMIN]
    tailors = repo.list_tailors()
    orders = repo.list_orders()
    escalations = repo.list_escalations()
    feedback_list = repo.list_feedback()

    pending_tailors = [t for t in tailors if t.get("approval_status") == APPROVAL_PENDING]
    approved_tailors = [t for t in tailors if t.get("approval_status") == APPROVAL_APPROVED]
    pending_orders = [o for o in orders if o.get("status") == "Pending"]
    open_escalations = [e for e in escalations if e.get("status") not in {"Resolved", "Closed"}]
    revenue_total = sum(
        float(o.get("estimated_price", 0)) for o in orders if o.get("status") != "Cancelled"
    )
    avg_rating = (
        round(sum(int(f.get("rating", 0)) for f in feedback_list) / len(feedback_list), 1)
        if feedback_list
        else 0.0
    )

    return (
        jsonify(
            {
                "metrics": {
                    "customer_count": len(customers),
                    "approved_tailor_count": len(approved_tailors),
                    "pending_tailor_count": len(pending_tailors),
                    "total_orders": len(orders),
                    "pending_order_count": len(pending_orders),
                    "open_escalation_count": len(open_escalations),
                    "revenue_total": revenue_total,
                    "avg_rating": avg_rating,
                },
                "recent_orders": orders[:6],
                "pending_tailors": _strip_list(pending_tailors[:5]),
                "open_escalations": open_escalations[:4],
            }
        ),
        200,
    )


@api_bp.route("/admin/customers", methods=["GET"])
@api_role_required(ROLE_ADMIN)
def api_admin_customers() -> tuple[Any, int]:
    repo = get_repo()
    customer_list = [c for c in repo.list_customers() if c.get("role") != ROLE_ADMIN]
    order_counts: dict[str, int] = {}
    for order in repo.list_orders():
        cid = order.get("customer_id", "")
        order_counts[cid] = order_counts.get(cid, 0) + 1
    sanitized = []
    for c in _strip_list(customer_list):
        c["order_count"] = order_counts.get(c.get("customer_id", ""), 0)
        sanitized.append(c)
    return jsonify({"customers": sanitized, "count": len(sanitized)}), 200


@api_bp.route("/admin/tailors", methods=["GET"])
@api_role_required(ROLE_ADMIN)
def api_admin_tailors() -> tuple[Any, int]:
    status_filter = (request.args.get("status") or "").strip().lower()
    valid = status_filter if status_filter in {APPROVAL_PENDING, APPROVAL_APPROVED, APPROVAL_REJECTED} else None
    tailors = _strip_list(get_repo().list_tailors(approval_status=valid))
    return jsonify({"tailors": tailors, "count": len(tailors)}), 200


@api_bp.route("/admin/tailors/<tailor_id>/decision", methods=["POST"])
@api_role_required(ROLE_ADMIN)
def api_admin_tailor_decision(tailor_id: str) -> tuple[Any, int]:
    repo = get_repo()
    tailor = repo.get_tailor_by_id(tailor_id)
    if not tailor:
        return _json_error("Tailor record not found.", 404)

    action = str(_get_payload().get("action") or "").strip().lower()
    if action == "approve":
        updated = repo.update_tailor(
            tailor_id,
            {"approval_status": APPROVAL_APPROVED, "availability_status": "Available"},
        )
        get_notification_service().notify_tailor_decision(updated or tailor, "approve")
        msg = f"Approved tailor profile for {tailor['full_name']}."
    elif action == "reject":
        updated = repo.update_tailor(
            tailor_id,
            {"approval_status": APPROVAL_REJECTED, "availability_status": "Unavailable"},
        )
        get_notification_service().notify_tailor_decision(updated or tailor, "reject")
        msg = f"Rejected tailor application for {tailor['full_name']}."
    else:
        return _json_error("Invalid action specified. Use 'approve' or 'reject'.", 400)

    return jsonify({"message": msg, "tailor": _strip_sensitive(updated)}), 200


@api_bp.route("/admin/tailors/<tailor_id>", methods=["PATCH", "PUT"])
@api_role_required(ROLE_ADMIN)
def api_admin_update_tailor(tailor_id: str) -> tuple[Any, int]:
    repo = get_repo()
    tailor = repo.get_tailor_by_id(tailor_id)
    if not tailor:
        return _json_error("Tailor record not found.", 404)

    data = _get_payload()
    specialty = sanitize_text(str(data.get("specialty", tailor.get("specialty", ""))), 80)
    availability = sanitize_text(str(data.get("availability_status", tailor.get("availability_status", "Available"))), 25)
    phone = sanitize_text(str(data.get("phone", tailor.get("phone", ""))), 25)
    shop_address = sanitize_text(str(data.get("shop_address", tailor.get("shop_address", ""))), 200)
    bio = sanitize_text(str(data.get("bio", tailor.get("bio", ""))), 400)
    try:
        experience_years = int(data.get("experience_years", tailor.get("experience_years", 0)))
        experience_years = max(0, min(60, experience_years))
    except (ValueError, TypeError):
        return _json_error("Years of experience must be a valid number.", 400)

    if specialty not in TAILOR_SPECIALTIES:
        return _json_error("Please select a valid specialty.", 400)
    if availability not in {"Available", "Busy", "Unavailable"}:
        return _json_error("Please select a valid availability status.", 400)
    if not is_valid_phone(phone):
        return _json_error("Please provide a valid phone number.", 400)

    updated = repo.update_tailor(
        tailor_id,
        {
            "specialty": specialty,
            "availability_status": availability,
            "phone": phone,
            "shop_address": shop_address,
            "bio": bio,
            "experience_years": experience_years,
        },
    )
    return (
        jsonify(
            {
                "message": f"Updated profile for {tailor['full_name']}.",
                "tailor": _strip_sensitive(updated),
            }
        ),
        200,
    )


@api_bp.route("/admin/orders", methods=["GET"])
@api_role_required(ROLE_ADMIN)
def api_admin_orders() -> tuple[Any, int]:
    status_filter = (request.args.get("status") or "").strip()
    valid = status_filter if status_filter in ORDER_STATUSES else None
    orders = get_repo().list_orders(status=valid)
    return jsonify({"orders": orders, "count": len(orders)}), 200


@api_bp.route("/admin/orders/<order_id>", methods=["PATCH", "PUT"])
@api_role_required(ROLE_ADMIN)
def api_admin_update_order(order_id: str) -> tuple[Any, int]:
    repo = get_repo()
    order = repo.get_order_by_id(order_id)
    if not order:
        return _json_error("Order not found.", 404)

    data = _get_payload()
    tailor_id = sanitize_text(str(data.get("tailor_id") or ""), 40)
    new_status = sanitize_text(str(data.get("status") or order.get("status", "Pending")), 40)
    admin_user = current_user()
    actor = admin_user["full_name"] if admin_user else "Administrator"

    prev_status = order.get("status", "Pending")
    prev_tailor_id = order.get("tailor_id", "")
    prev_tailor = repo.get_tailor_by_id(prev_tailor_id) if prev_tailor_id else None
    new_tailor = None
    updates: dict[str, Any] = {}
    note_parts: list[str] = []

    if tailor_id:
        tailor = repo.get_tailor_by_id(tailor_id)
        if not tailor or tailor.get("approval_status") != APPROVAL_APPROVED:
            return _json_error("Please choose an approved tailor.", 400)
        new_tailor = tailor
        if tailor_id != prev_tailor_id:
            updates["tailor_id"] = tailor["tailor_id"]
            updates["tailor_name"] = tailor["full_name"]
            note_parts.append(f"Assigned to {tailor['full_name']}")
        if new_status == "Pending":
            new_status = "Assigned"
    elif "tailor_id" in data and new_status == "Pending" and prev_tailor_id:
        updates["tailor_id"] = ""
        updates["tailor_name"] = ""
        note_parts.append("Unassigned tailor")

    if new_status not in ORDER_STATUSES:
        return _json_error("Invalid order status.", 400)

    status_changed = new_status != prev_status
    tailor_changed = "tailor_id" in updates
    if not status_changed and not tailor_changed:
        return jsonify({"message": f"No changes were made to order {order_id}.", "order": order}), 200

    updates["status"] = new_status
    if new_status == "Assigned" and int(order.get("progress_percent", 0)) < 20:
        updates["progress_percent"] = 20
        updates["progress_note"] = f"Assigned to {updates.get('tailor_name') or order.get('tailor_name') or 'tailor'}."
    elif new_status == "Completed":
        updates["progress_percent"] = 100

    history = list(order.get("status_history") or [])
    if status_changed:
        note_parts.append(f"Status set to {new_status}")
    history.append(
        {
            "status": new_status,
            "note": ". ".join(note_parts) + ".",
            "updated_by": actor,
            "timestamp": utc_now_iso(),
        }
    )
    updates["status_history"] = history

    already_counted = bool(order.get("completion_counted")) or (prev_status == "Completed")
    if new_status == "Completed":
        updates["completion_counted"] = True

    updated = repo.update_order(order_id, updates)
    effective_tailor = new_tailor or prev_tailor
    if new_status == "Completed" and not already_counted and effective_tailor:
        repo.update_tailor(
            effective_tailor["tailor_id"],
            {"completed_orders": int(effective_tailor.get("completed_orders", 0)) + 1},
        )
    if updated:
        notifier = get_notification_service()
        if tailor_changed and new_tailor:
            notifier.notify_order_assigned(
                updated,
                new_tailor,
                prev_tailor=prev_tailor,
                actor=actor,
                notify_customer=not status_changed,
            )
        elif tailor_changed and prev_tailor:
            notifier.notify_order_unassigned(
                updated,
                prev_tailor,
                actor=actor,
            )
        if status_changed:
            notifier.notify_order_status_changed(
                updated,
                prev_status=prev_status,
                new_status=new_status,
                actor=actor,
                note=". ".join(note_parts),
                tailor=effective_tailor,
            )
    return jsonify({"message": f"Updated order {order_id}.", "order": updated}), 200


@api_bp.route("/admin/feedback", methods=["GET"])
@api_role_required(ROLE_ADMIN)
def api_admin_feedback() -> tuple[Any, int]:
    items = get_repo().list_feedback()
    return jsonify({"feedback": items, "count": len(items)}), 200


@api_bp.route("/admin/feedback/<feedback_id>", methods=["PATCH", "PUT"])
@api_role_required(ROLE_ADMIN)
def api_admin_update_feedback(feedback_id: str) -> tuple[Any, int]:
    repo = get_repo()
    existing_fb = repo.get_feedback_by_id(feedback_id)
    if not existing_fb:
        return _json_error("Feedback entry not found.", 404)
    response_text = sanitize_text(str(_get_payload().get("admin_response") or ""), 500)
    updated = repo.update_feedback(feedback_id, {"admin_response": response_text})
    if updated and response_text and response_text != existing_fb.get("admin_response", ""):
        cust = repo.get_customer_by_id(updated.get("customer_id", "")) or {}
        get_notification_service().notify_feedback_response(updated, cust.get("email", ""))
    return jsonify({"message": "Response saved to customer feedback.", "feedback": updated}), 200


@api_bp.route("/admin/escalations", methods=["GET"])
@api_role_required(ROLE_ADMIN)
def api_admin_escalations() -> tuple[Any, int]:
    status_filter = (request.args.get("status") or "").strip()
    valid = status_filter if status_filter in ESCALATION_STATUSES else None
    items = get_repo().list_escalations(status=valid)
    return jsonify({"escalations": items, "count": len(items)}), 200


@api_bp.route("/admin/escalations/<escalation_id>", methods=["PATCH", "PUT"])
@api_role_required(ROLE_ADMIN)
def api_admin_update_escalation(escalation_id: str) -> tuple[Any, int]:
    repo = get_repo()
    esc = repo.get_escalation_by_id(escalation_id)
    if not esc:
        return _json_error("Escalation not found.", 404)
    data = _get_payload()
    new_status = sanitize_text(str(data.get("status") or ""), 30)
    new_priority = sanitize_text(str(data.get("priority") or ""), 20)
    admin_notes = sanitize_text(str(data.get("admin_notes") or ""), 600)
    if new_status not in ESCALATION_STATUSES or new_priority not in ESCALATION_PRIORITIES:
        return _json_error("Invalid escalation status or priority.", 400)
    updated = repo.update_escalation(
        escalation_id,
        {"status": new_status, "priority": new_priority, "admin_notes": admin_notes},
    )
    if updated and (
        esc.get("status") != new_status
        or esc.get("priority") != new_priority
        or esc.get("admin_notes", "") != admin_notes
    ):
        cust = repo.get_customer_by_id(updated.get("customer_id", "")) or {}
        get_notification_service().notify_escalation_updated(updated, cust.get("email", ""))
    return (
        jsonify(
            {
                "message": f"Escalation {escalation_id} updated to {new_status}.",
                "escalation": updated,
            }
        ),
        200,
    )
