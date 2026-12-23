"""Tailor workbench blueprint."""

from __future__ import annotations

from datetime import date

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from models.constants import (
    MEASUREMENT_FIELDS,
    ORDER_STATUSES,
    ROLE_TAILOR,
    STITCHING_PROGRESS_STEPS,
)
from models.entities import utc_now_iso
from services.auth_service import current_user, parse_iso_date, role_required, sanitize_text
from services.data_service import get_repo
from services.notification_service import get_notification_service

tailor_bp = Blueprint("tailor", __name__, url_prefix="/tailor")

TAILOR_ALLOWED_STATUSES = [
    "Assigned",
    "In Progress",
    "Ready for Fitting",
    "Ready for Delivery",
    "Completed",
]


def _get_active_tailor() -> dict:
    user = current_user()
    assert user is not None
    tailor = get_repo().get_tailor_by_id(user["user_id"])
    if not tailor:
        abort(404)
    return tailor


@tailor_bp.route("/dashboard")
@role_required(ROLE_TAILOR)
def dashboard() -> str:
    repo = get_repo()
    tailor = _get_active_tailor()
    assigned = repo.list_orders_by_tailor(tailor["tailor_id"])

    active = [o for o in assigned if o.get("status") not in {"Completed", "Cancelled"}]
    in_progress = [o for o in assigned if o.get("status") in {"In Progress", "Ready for Fitting"}]
    ready = [o for o in assigned if o.get("status") == "Ready for Delivery"]
    completed = [o for o in assigned if o.get("status") == "Completed"]

    today_iso = date.today().isoformat()
    upcoming_pickups = sorted(
        [o for o in active if o.get("pickup_date", "") >= today_iso],
        key=lambda x: x.get("pickup_date", "9999-12-31"),
    )[:4]

    return render_template(
        "tailor/dashboard.html",
        tailor=tailor,
        orders=active[:6],
        total_assigned=len(assigned),
        active_count=len(active),
        in_progress_count=len(in_progress),
        ready_count=len(ready),
        completed_count=len(completed),
        upcoming_pickups=upcoming_pickups,
    )


@tailor_bp.route("/orders")
@role_required(ROLE_TAILOR)
def orders() -> str:
    repo = get_repo()
    tailor = _get_active_tailor()
    status_filter = (request.args.get("status") or "").strip()
    all_orders = repo.list_orders_by_tailor(tailor["tailor_id"])
    filtered = (
        [o for o in all_orders if o.get("status") == status_filter]
        if status_filter
        else all_orders
    )
    return render_template(
        "tailor/orders.html",
        tailor=tailor,
        orders=filtered,
        status_filter=status_filter,
        statuses=ORDER_STATUSES,
    )


@tailor_bp.route("/orders/<order_id>", methods=["GET", "POST"])
@role_required(ROLE_TAILOR)
def order_detail(order_id: str) -> object:
    repo = get_repo()
    tailor = _get_active_tailor()
    order = repo.get_order_by_id(order_id)
    if not order or order.get("tailor_id") != tailor["tailor_id"]:
        abort(404)

    customer = repo.get_customer_by_id(order["customer_id"]) or {}

    if request.method == "POST":
        if order.get("status") == "Cancelled":
            flash("Cancelled orders cannot be modified.", "warning")
            return redirect(url_for("tailor.order_detail", order_id=order_id))
        if order.get("status") == "Completed":
            flash("Completed orders cannot be modified by tailors. Contact an administrator if a change is needed.", "warning")
            return redirect(url_for("tailor.order_detail", order_id=order_id))

        new_status = sanitize_text(request.form.get("status"), 40)
        progress_raw = (request.form.get("progress_percent") or "").strip()
        progress_note = sanitize_text(request.form.get("progress_note"), 400)
        delivery_date_raw = (request.form.get("delivery_date") or "").strip()

        if new_status not in TAILOR_ALLOWED_STATUSES:
            flash("Please select a valid order status.", "danger")
            return redirect(url_for("tailor.order_detail", order_id=order_id))

        try:
            progress_percent = int(progress_raw)
            if progress_percent < 0 or progress_percent > 100:
                flash("Progress percentage must be between 0 and 100.", "danger")
                return redirect(url_for("tailor.order_detail", order_id=order_id))
        except ValueError:
            progress_percent = int(order.get("progress_percent", 0))

        if new_status == "Completed":
            progress_percent = 100

        updates: dict = {}
        schedule_changes: list[str] = []
        if delivery_date_raw and delivery_date_raw != order.get("delivery_date", ""):
            parsed_delivery = parse_iso_date(delivery_date_raw)
            pickup_ref = parse_iso_date(order.get("pickup_date", "")) or date.today()
            if not parsed_delivery or parsed_delivery < pickup_ref:
                flash("Delivery date must be on or after the pickup date.", "danger")
                return redirect(url_for("tailor.order_detail", order_id=order_id))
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
            flash("No changes were made to this order.", "info")
            return redirect(url_for("tailor.order_detail", order_id=order_id))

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
        flash(f"Order {order_id} updated to '{new_status}' ({progress_percent}%).", "success")
        return redirect(url_for("tailor.order_detail", order_id=order_id))

    measurements = order.get("measurement_snapshot") or customer.get("measurements") or {}
    return render_template(
        "tailor/order_detail.html",
        tailor=tailor,
        order=order,
        customer=customer,
        measurements=measurements,
        measurement_fields=MEASUREMENT_FIELDS,
        progress_steps=STITCHING_PROGRESS_STEPS,
        allowed_statuses=TAILOR_ALLOWED_STATUSES,
    )


@tailor_bp.route("/schedule")
@role_required(ROLE_TAILOR)
def schedule() -> str:
    repo = get_repo()
    tailor = _get_active_tailor()
    orders = [
        o
        for o in repo.list_orders_by_tailor(tailor["tailor_id"])
        if o.get("status") not in {"Cancelled"}
    ]
    pickups = sorted(orders, key=lambda x: x.get("pickup_date", "9999-12-31"))
    deliveries = sorted(orders, key=lambda x: x.get("delivery_date", "9999-12-31"))
    return render_template(
        "tailor/schedule.html",
        tailor=tailor,
        pickups=pickups,
        deliveries=deliveries,
        today_iso=date.today().isoformat(),
    )
