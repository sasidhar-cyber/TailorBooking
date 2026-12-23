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
from services.auth_service import current_user, role_required, sanitize_text
from services.data_service import get_repo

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
        new_status = sanitize_text(request.form.get("status"), 40)
        progress_raw = (request.form.get("progress_percent") or "").strip()
        progress_note = sanitize_text(request.form.get("progress_note"), 400)

        if new_status not in TAILOR_ALLOWED_STATUSES:
            flash("Please select a valid order status.", "danger")
            return redirect(url_for("tailor.order_detail", order_id=order_id))

        try:
            progress_percent = max(0, min(100, int(progress_raw)))
        except ValueError:
            progress_percent = int(order.get("progress_percent", 0))

        if new_status == "Completed":
            progress_percent = 100

        history = list(order.get("status_history") or [])
        history.append(
            {
                "status": new_status,
                "note": progress_note or f"Progress updated to {progress_percent}%.",
                "updated_by": tailor["full_name"],
                "timestamp": utc_now_iso(),
            }
        )

        was_completed = order.get("status") == "Completed"
        repo.update_order(
            order_id,
            {
                "status": new_status,
                "progress_percent": progress_percent,
                "progress_note": progress_note or order.get("progress_note", ""),
                "status_history": history,
            },
        )
        if new_status == "Completed" and not was_completed:
            repo.update_tailor(
                tailor["tailor_id"],
                {"completed_orders": int(tailor.get("completed_orders", 0)) + 1},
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
