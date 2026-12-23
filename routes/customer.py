"""Customer portal blueprint."""

from __future__ import annotations

import uuid
from datetime import date, timedelta

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from models.constants import (
    ESCALATION_CATEGORIES,
    ESCALATION_PRIORITIES,
    MEASUREMENT_FIELDS,
    ORDER_STAGES,
    ROLE_CUSTOMER,
    SERVICE_BY_NAME,
    SERVICE_CATALOG,
    TIME_SLOTS,
)
from models.entities import Escalation, Feedback, Order, utc_now_iso
from services.auth_service import (
    current_user,
    is_valid_phone,
    parse_iso_date,
    role_required,
    sanitize_text,
)
from services.data_service import get_repo
from services.notification_service import get_notification_service

customer_bp = Blueprint("customer", __name__, url_prefix="/customer")


def _get_active_customer() -> dict:
    user = current_user()
    assert user is not None
    customer = get_repo().get_customer_by_id(user["user_id"])
    if not customer:
        abort(404)
    return customer


@customer_bp.route("/dashboard")
@role_required(ROLE_CUSTOMER)
def dashboard() -> str:
    repo = get_repo()
    customer = _get_active_customer()
    orders = repo.list_orders_by_customer(customer["customer_id"])
    escalations = repo.list_escalations_by_customer(customer["customer_id"])
    feedback_items = repo.list_feedback_by_customer(customer["customer_id"])

    active_orders = [o for o in orders if o.get("status") not in {"Completed", "Cancelled"}]
    completed_orders = [o for o in orders if o.get("status") == "Completed"]
    open_escalations = [e for e in escalations if e.get("status") not in {"Resolved", "Closed"}]

    filled_measurements = len([v for v in customer.get("measurements", {}).values() if str(v).strip()])
    measurement_completeness = int((filled_measurements / len(MEASUREMENT_FIELDS)) * 100)

    return render_template(
        "customer/dashboard.html",
        customer=customer,
        orders=orders[:5],
        total_orders=len(orders),
        active_order_count=len(active_orders),
        completed_order_count=len(completed_orders),
        open_escalation_count=len(open_escalations),
        feedback_count=len(feedback_items),
        measurement_completeness=measurement_completeness,
    )


@customer_bp.route("/profile", methods=["GET", "POST"])
@role_required(ROLE_CUSTOMER)
def profile() -> object:
    repo = get_repo()
    customer = _get_active_customer()

    if request.method == "POST":
        full_name = sanitize_text(request.form.get("full_name"), 100)
        phone = sanitize_text(request.form.get("phone"), 25)
        address = sanitize_text(request.form.get("address"), 200)
        city = sanitize_text(request.form.get("city"), 60)
        postal_code = sanitize_text(request.form.get("postal_code"), 20)

        if len(full_name) < 2:
            flash("Full name must be at least 2 characters.", "danger")
            return render_template("customer/profile.html", customer=customer), 400
        if not is_valid_phone(phone):
            flash("Please provide a valid phone number.", "danger")
            return render_template("customer/profile.html", customer=customer), 400

        updated = repo.update_customer(
            customer["customer_id"],
            {
                "full_name": full_name,
                "phone": phone,
                "address": address,
                "city": city,
                "postal_code": postal_code,
            },
        )
        # Keep displayed session name in sync
        from flask import session

        session["full_name"] = full_name
        flash("Your profile has been updated.", "success")
        return redirect(url_for("customer.profile")) if updated else render_template("customer/profile.html", customer=customer)

    return render_template("customer/profile.html", customer=customer)


@customer_bp.route("/measurements", methods=["GET", "POST"])
@role_required(ROLE_CUSTOMER)
def measurements() -> object:
    repo = get_repo()
    customer = _get_active_customer()

    if request.method == "POST":
        unit = (request.form.get("measurement_unit") or "inches").strip().lower()
        if unit not in {"inches", "cm"}:
            unit = "inches"
        notes = sanitize_text(request.form.get("measurement_notes"), 400)
        values: dict[str, str] = {}
        invalid_fields: list[str] = []

        for field in MEASUREMENT_FIELDS:
            raw = (request.form.get(field["key"]) or "").strip()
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
            groups: dict[str, list[dict]] = {}
            for field in MEASUREMENT_FIELDS:
                groups.setdefault(field["group"], []).append(field)
            flash(
                "Please enter valid positive numbers for: " + ", ".join(invalid_fields),
                "danger",
            )
            return (
                render_template(
                    "customer/measurements.html",
                    customer=customer,
                    fields=MEASUREMENT_FIELDS,
                    field_groups=groups,
                ),
                400,
            )

        updated = repo.update_customer(
            customer["customer_id"],
            {
                "measurements": values,
                "measurement_unit": unit,
                "measurement_notes": notes,
                "measurements_updated_at": date.today().isoformat(),
            },
        )
        if updated:
            active_orders = [
                o
                for o in repo.list_orders_by_customer(customer["customer_id"])
                if o.get("status") not in {"Completed", "Cancelled"} and o.get("tailor_id")
            ]
            tailors_by_id = {}
            for order in active_orders:
                tid = order.get("tailor_id", "")
                if tid and tid not in tailors_by_id:
                    tailor = repo.get_tailor_by_id(tid)
                    if tailor:
                        tailors_by_id[tid] = tailor
            get_notification_service().notify_measurements_updated(
                updated,
                active_orders=active_orders,
                tailors_by_id=tailors_by_id,
            )
        flash("Body measurements saved successfully.", "success")
        return redirect(url_for("customer.measurements"))

    groups: dict[str, list[dict]] = {}
    for field in MEASUREMENT_FIELDS:
        groups.setdefault(field["group"], []).append(field)

    return render_template(
        "customer/measurements.html",
        customer=customer,
        fields=MEASUREMENT_FIELDS,
        field_groups=groups,
    )


@customer_bp.route("/book", methods=["GET", "POST"])
@role_required(ROLE_CUSTOMER)
def book() -> object:
    repo = get_repo()
    customer = _get_active_customer()
    today_iso = date.today().isoformat()
    default_pickup = (date.today() + timedelta(days=1)).isoformat()
    default_delivery = (date.today() + timedelta(days=7)).isoformat()
    default_address = ", ".join(
        part for part in [customer.get("address", ""), customer.get("city", ""), customer.get("postal_code", "")] if part
    )

    if request.method == "POST":
        service_type = sanitize_text(request.form.get("service_type"), 100)
        garment_description = sanitize_text(request.form.get("garment_description"), 400)
        fabric_type = sanitize_text(request.form.get("fabric_type"), 80) or "Customer Provided"
        fabric_source = sanitize_text(request.form.get("fabric_source"), 40) or "Customer's own fabric"
        appointment_date_raw = (request.form.get("appointment_date") or "").strip()
        appointment_slot = sanitize_text(request.form.get("appointment_slot"), 40)
        pickup_date_raw = (request.form.get("pickup_date") or "").strip()
        delivery_date_raw = (request.form.get("delivery_date") or "").strip()
        pickup_address = sanitize_text(request.form.get("pickup_address"), 250)
        special_instructions = sanitize_text(request.form.get("special_instructions"), 400)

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
            for err in errors:
                flash(err, "danger")
            return (
                render_template(
                    "customer/book.html",
                    customer=customer,
                    services=SERVICE_CATALOG,
                    time_slots=TIME_SLOTS,
                    today_iso=today_iso,
                    default_pickup=pickup_date_raw or default_pickup,
                    default_delivery=delivery_date_raw or default_delivery,
                    default_address=pickup_address or default_address,
                    form_data=request.form,
                ),
                400,
            )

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

        # Trigger SNS notification (mocked locally if SNS_ENABLED=false)
        notif, _admin_notifs = get_notification_service().notify_booking_created(saved)
        if notif.get("status") == "sent":
            if notif.get("delivery_scope") in {"direct_email", "recipient_isolated_email"}:
                flash(f"Booking {order_id} confirmed successfully! A confirmation email has been sent to your registered email address.", "success")
            else:
                flash(f"Booking {order_id} confirmed successfully! A booking notification alert has been queued.", "success")
        elif notif.get("status") == "pending_confirmation":
            flash(
                f"Booking {order_id} created! Please check your email inbox and confirm your TailorBooking notification subscription to receive booking emails.",
                "info",
            )
        elif notif.get("status") == "simulated":
            flash(
                f"Booking {order_id} created successfully! Your confirmation details are available in your account.",
                "success",
            )
        else:
            flash(
                f"Booking {order_id} created, though sending the confirmation notification encountered an issue.",
                "warning",
            )
        return redirect(url_for("customer.order_detail", order_id=order_id))

    selected_code = request.args.get("service", "")
    return render_template(
        "customer/book.html",
        customer=customer,
        services=SERVICE_CATALOG,
        time_slots=TIME_SLOTS,
        today_iso=today_iso,
        default_pickup=default_pickup,
        default_delivery=default_delivery,
        default_address=default_address,
        selected_code=selected_code,
        form_data={},
    )


@customer_bp.route("/orders")
@role_required(ROLE_CUSTOMER)
def orders() -> str:
    repo = get_repo()
    customer = _get_active_customer()
    status_filter = (request.args.get("status") or "").strip()
    all_orders = repo.list_orders_by_customer(customer["customer_id"])
    filtered = (
        [o for o in all_orders if o.get("status") == status_filter]
        if status_filter
        else all_orders
    )
    return render_template(
        "customer/orders.html",
        customer=customer,
        orders=filtered,
        status_filter=status_filter,
        statuses=ORDER_STAGES + ["Cancelled"],
    )


@customer_bp.route("/orders/<order_id>")
@role_required(ROLE_CUSTOMER)
def order_detail(order_id: str) -> str:
    repo = get_repo()
    customer = _get_active_customer()
    order = repo.get_order_by_id(order_id)
    if not order or order.get("customer_id") != customer["customer_id"]:
        abort(404)

    current_stage_idx = (
        ORDER_STAGES.index(order["status"]) if order.get("status") in ORDER_STAGES else -1
    )
    existing_feedback = repo.list_feedback_by_order(order_id)
    can_modify = order.get("status") in {"Pending", "Confirmed", "Assigned"}
    return render_template(
        "customer/order_detail.html",
        customer=customer,
        order=order,
        stages=ORDER_STAGES,
        current_stage_idx=current_stage_idx,
        measurement_fields=MEASUREMENT_FIELDS,
        existing_feedback=existing_feedback,
        can_modify=can_modify,
        time_slots=TIME_SLOTS,
        today_iso=date.today().isoformat(),
    )


@customer_bp.route("/orders/<order_id>/update", methods=["POST"])
@role_required(ROLE_CUSTOMER)
def update_order(order_id: str) -> object:
    repo = get_repo()
    customer = _get_active_customer()
    order = repo.get_order_by_id(order_id)
    if not order or order.get("customer_id") != customer["customer_id"]:
        abort(404)
    if order.get("status") not in {"Pending", "Confirmed", "Assigned"}:
        flash("This order can no longer be modified because work has already progressed.", "warning")
        return redirect(url_for("customer.order_detail", order_id=order_id))

    fabric_type = sanitize_text(request.form.get("fabric_type"), 80) or order.get("fabric_type", "Customer Provided")
    fabric_source = sanitize_text(request.form.get("fabric_source"), 40) or order.get("fabric_source", "Customer's own fabric")
    appointment_date_raw = (request.form.get("appointment_date") or "").strip()
    appointment_slot = sanitize_text(request.form.get("appointment_slot"), 40) or order.get("appointment_slot", "")
    pickup_date_raw = (request.form.get("pickup_date") or "").strip()
    delivery_date_raw = (request.form.get("delivery_date") or "").strip()
    pickup_address = sanitize_text(request.form.get("pickup_address"), 250)
    special_instructions = sanitize_text(request.form.get("special_instructions"), 400)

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
        for err in errors:
            flash(err, "danger")
        return redirect(url_for("customer.order_detail", order_id=order_id))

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
    updates: dict = {}
    changes: list[str] = []
    for key, (label, new_val) in candidates.items():
        old_val = order.get(key, "")
        if str(old_val) != str(new_val):
            updates[key] = new_val
            changes.append(f"{label}: '{old_val or 'Not set'}' -> '{new_val or 'Not set'}'")

    if not updates:
        flash("No changes were detected on your booking.", "info")
        return redirect(url_for("customer.order_detail", order_id=order_id))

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
    flash(f"Booking {order_id} updated successfully.", "success")
    return redirect(url_for("customer.order_detail", order_id=order_id))


@customer_bp.route("/orders/<order_id>/cancel", methods=["POST"])
@role_required(ROLE_CUSTOMER)
def cancel_order(order_id: str) -> object:
    repo = get_repo()
    customer = _get_active_customer()
    order = repo.get_order_by_id(order_id)
    if not order or order.get("customer_id") != customer["customer_id"]:
        abort(404)
    if order.get("status") not in {"Pending", "Confirmed", "Assigned"}:
        flash("Only pending, confirmed, or newly assigned bookings can be cancelled online.", "warning")
        return redirect(url_for("customer.order_detail", order_id=order_id))

    reason = sanitize_text(request.form.get("cancel_reason"), 250) or "Cancelled by customer."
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
    flash(f"Booking {order_id} has been cancelled.", "info")
    return redirect(url_for("customer.order_detail", order_id=order_id))


@customer_bp.route("/feedback", methods=["GET", "POST"])
@role_required(ROLE_CUSTOMER)
def feedback() -> object:
    repo = get_repo()
    customer = _get_active_customer()
    orders = repo.list_orders_by_customer(customer["customer_id"])

    if request.method == "POST":
        order_id = sanitize_text(request.form.get("order_id"), 40)
        rating_raw = (request.form.get("rating") or "").strip()
        comments = sanitize_text(request.form.get("comments"), 600)

        order = repo.get_order_by_id(order_id)
        if not order or order.get("customer_id") != customer["customer_id"]:
            flash("Please select one of your valid orders.", "danger")
            return redirect(url_for("customer.feedback"))

        try:
            rating = int(rating_raw)
        except ValueError:
            rating = 0

        if rating < 1 or rating > 5:
            flash("Rating must be between 1 and 5 stars.", "danger")
            return redirect(url_for("customer.feedback"))
        if len(comments) < 5:
            flash("Please share a short comment about your experience.", "danger")
            return redirect(url_for("customer.feedback"))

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
        saved_fb = repo.save_feedback(item.to_dict())
        get_notification_service().notify_feedback_submitted(saved_fb)
        flash("Thank you! Your feedback has been submitted.", "success")
        return redirect(url_for("customer.feedback"))

    feedback_list = repo.list_feedback_by_customer(customer["customer_id"])
    return render_template(
        "customer/feedback.html",
        customer=customer,
        orders=orders,
        feedback_list=feedback_list,
        selected_order_id=sanitize_text(request.args.get("order_id"), 40),
    )


@customer_bp.route("/complaints", methods=["GET", "POST"])
@role_required(ROLE_CUSTOMER)
def complaints() -> object:
    repo = get_repo()
    customer = _get_active_customer()
    orders = repo.list_orders_by_customer(customer["customer_id"])

    if request.method == "POST":
        order_id = sanitize_text(request.form.get("order_id"), 40)
        category = sanitize_text(request.form.get("category"), 80)
        priority = sanitize_text(request.form.get("priority"), 20)
        subject = sanitize_text(request.form.get("subject"), 120)
        description = sanitize_text(request.form.get("description"), 800)

        errors: list[str] = []
        order = repo.get_order_by_id(order_id) if order_id else None
        if order_id and (not order or order.get("customer_id") != customer["customer_id"]):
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
            for err in errors:
                flash(err, "danger")
        else:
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
            saved_esc = repo.save_escalation(esc.to_dict())
            get_notification_service().notify_escalation_submitted(saved_esc)
            flash(
                f"Complaint {esc.escalation_id} logged. Our admin team will review it shortly.",
                "success",
            )
            return redirect(url_for("customer.complaints"))

    escalations = repo.list_escalations_by_customer(customer["customer_id"])
    return render_template(
        "customer/complaints.html",
        customer=customer,
        orders=orders,
        escalations=escalations,
        categories=ESCALATION_CATEGORIES,
        priorities=ESCALATION_PRIORITIES,
        selected_order_id=sanitize_text(request.args.get("order_id"), 40),
    )
