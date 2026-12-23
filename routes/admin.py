"""Administrator console blueprint."""

from __future__ import annotations

from flask import Blueprint, flash, redirect, render_template, request, url_for

from models.constants import (
    APPROVAL_APPROVED,
    APPROVAL_PENDING,
    APPROVAL_REJECTED,
    ESCALATION_PRIORITIES,
    ESCALATION_STATUSES,
    ORDER_STATUSES,
    ROLE_ADMIN,
    TAILOR_SPECIALTIES,
)
from models.entities import utc_now_iso
from services.auth_service import current_user, role_required, sanitize_text
from services.data_service import get_repo

admin_bp = Blueprint("admin", __name__, url_prefix="/admin")


@admin_bp.route("/dashboard")
@role_required(ROLE_ADMIN)
def dashboard() -> str:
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

    return render_template(
        "admin/dashboard.html",
        customer_count=len(customers),
        approved_tailor_count=len(approved_tailors),
        pending_tailor_count=len(pending_tailors),
        total_orders=len(orders),
        pending_order_count=len(pending_orders),
        open_escalation_count=len(open_escalations),
        revenue_total=revenue_total,
        avg_rating=avg_rating,
        recent_orders=orders[:6],
        pending_tailors=pending_tailors[:5],
        open_escalations=open_escalations[:4],
    )


@admin_bp.route("/customers")
@role_required(ROLE_ADMIN)
def customers() -> str:
    repo = get_repo()
    customer_list = [c for c in repo.list_customers() if c.get("role") != ROLE_ADMIN]
    all_orders = repo.list_orders()
    order_counts: dict[str, int] = {}
    for order in all_orders:
        cid = order.get("customer_id", "")
        order_counts[cid] = order_counts.get(cid, 0) + 1

    return render_template(
        "admin/customers.html",
        customers=customer_list,
        order_counts=order_counts,
    )


@admin_bp.route("/tailors")
@role_required(ROLE_ADMIN)
def tailors() -> str:
    repo = get_repo()
    status_filter = (request.args.get("status") or "").strip().lower()
    tailor_list = repo.list_tailors(
        approval_status=status_filter if status_filter in {APPROVAL_PENDING, APPROVAL_APPROVED, APPROVAL_REJECTED} else None
    )
    return render_template(
        "admin/tailors.html",
        tailors=tailor_list,
        status_filter=status_filter,
        specialties=TAILOR_SPECIALTIES,
    )


@admin_bp.route("/tailors/<tailor_id>/decision", methods=["POST"])
@role_required(ROLE_ADMIN)
def tailor_decision(tailor_id: str) -> object:
    repo = get_repo()
    tailor = repo.get_tailor_by_id(tailor_id)
    if not tailor:
        flash("Tailor record not found.", "danger")
        return redirect(url_for("admin.tailors"))

    action = (request.form.get("action") or "").strip().lower()
    if action == "approve":
        repo.update_tailor(
            tailor_id,
            {
                "approval_status": APPROVAL_APPROVED,
                "availability_status": "Available",
            },
        )
        flash(f"Approved tailor profile for {tailor['full_name']}.", "success")
    elif action == "reject":
        repo.update_tailor(
            tailor_id,
            {
                "approval_status": APPROVAL_REJECTED,
                "availability_status": "Unavailable",
            },
        )
        flash(f"Rejected tailor application for {tailor['full_name']}.", "warning")
    else:
        flash("Invalid action specified.", "danger")

    return redirect(url_for("admin.tailors"))


@admin_bp.route("/tailors/<tailor_id>/update", methods=["POST"])
@role_required(ROLE_ADMIN)
def update_tailor_profile(tailor_id: str) -> object:
    repo = get_repo()
    tailor = repo.get_tailor_by_id(tailor_id)
    if not tailor:
        flash("Tailor record not found.", "danger")
        return redirect(url_for("admin.tailors"))

    specialty = sanitize_text(request.form.get("specialty"), 80)
    availability = sanitize_text(request.form.get("availability_status"), 25)
    phone = sanitize_text(request.form.get("phone"), 25)
    shop_address = sanitize_text(request.form.get("shop_address"), 200)
    bio = sanitize_text(request.form.get("bio"), 400)
    try:
        experience_years = max(0, min(60, int(request.form.get("experience_years", tailor.get("experience_years", 0)))))
    except ValueError:
        experience_years = int(tailor.get("experience_years", 0))

    if specialty not in TAILOR_SPECIALTIES:
        specialty = tailor.get("specialty", TAILOR_SPECIALTIES[0])
    if availability not in {"Available", "Busy", "Unavailable"}:
        availability = tailor.get("availability_status", "Available")

    repo.update_tailor(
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
    flash(f"Updated profile for {tailor['full_name']}.", "success")
    return redirect(url_for("admin.tailors"))


@admin_bp.route("/orders")
@role_required(ROLE_ADMIN)
def orders() -> str:
    repo = get_repo()
    status_filter = (request.args.get("status") or "").strip()
    order_list = repo.list_orders(status=status_filter if status_filter in ORDER_STATUSES else None)
    approved_tailors = repo.list_tailors(approval_status=APPROVAL_APPROVED)
    return render_template(
        "admin/orders.html",
        orders=order_list,
        approved_tailors=approved_tailors,
        statuses=ORDER_STATUSES,
        status_filter=status_filter,
    )


@admin_bp.route("/orders/<order_id>/assign", methods=["POST"])
@role_required(ROLE_ADMIN)
def assign_order(order_id: str) -> object:
    repo = get_repo()
    order = repo.get_order_by_id(order_id)
    if not order:
        flash("Order not found.", "danger")
        return redirect(url_for("admin.orders"))

    tailor_id = sanitize_text(request.form.get("tailor_id"), 40)
    new_status = sanitize_text(request.form.get("status"), 40) or order.get("status", "Pending")
    admin_user = current_user()
    actor = admin_user["full_name"] if admin_user else "Administrator"

    updates: dict = {}
    note_parts: list[str] = []

    if tailor_id:
        tailor = repo.get_tailor_by_id(tailor_id)
        if not tailor or tailor.get("approval_status") != APPROVAL_APPROVED:
            flash("Please choose an approved tailor.", "danger")
            return redirect(url_for("admin.orders"))
        updates["tailor_id"] = tailor["tailor_id"]
        updates["tailor_name"] = tailor["full_name"]
        if new_status == "Pending":
            new_status = "Assigned"
        note_parts.append(f"Assigned to {tailor['full_name']}")
    elif new_status == "Pending":
        updates["tailor_id"] = ""
        updates["tailor_name"] = ""

    if new_status not in ORDER_STATUSES:
        flash("Invalid order status.", "danger")
        return redirect(url_for("admin.orders"))

    updates["status"] = new_status
    if new_status == "Assigned" and int(order.get("progress_percent", 0)) < 20:
        updates["progress_percent"] = 20
        updates["progress_note"] = f"Assigned to {updates.get('tailor_name', 'tailor')}."
    elif new_status == "Completed":
        updates["progress_percent"] = 100

    history = list(order.get("status_history") or [])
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

    repo.update_order(order_id, updates)
    flash(f"Updated order {order_id}.", "success")
    return redirect(url_for("admin.orders"))


@admin_bp.route("/feedback", methods=["GET", "POST"])
@role_required(ROLE_ADMIN)
def feedback() -> object:
    repo = get_repo()
    if request.method == "POST":
        feedback_id = sanitize_text(request.form.get("feedback_id"), 40)
        response_text = sanitize_text(request.form.get("admin_response"), 500)
        if not repo.get_feedback_by_id(feedback_id):
            flash("Feedback entry not found.", "danger")
        else:
            repo.update_feedback(feedback_id, {"admin_response": response_text})
            flash("Response saved to customer feedback.", "success")
        return redirect(url_for("admin.feedback"))

    feedback_list = repo.list_feedback()
    return render_template("admin/feedback.html", feedback_list=feedback_list)


@admin_bp.route("/escalations", methods=["GET", "POST"])
@role_required(ROLE_ADMIN)
def escalations() -> object:
    repo = get_repo()
    if request.method == "POST":
        escalation_id = sanitize_text(request.form.get("escalation_id"), 40)
        new_status = sanitize_text(request.form.get("status"), 30)
        new_priority = sanitize_text(request.form.get("priority"), 20)
        admin_notes = sanitize_text(request.form.get("admin_notes"), 600)

        esc = repo.get_escalation_by_id(escalation_id)
        if not esc:
            flash("Escalation not found.", "danger")
        elif new_status not in ESCALATION_STATUSES or new_priority not in ESCALATION_PRIORITIES:
            flash("Invalid escalation status or priority.", "danger")
        else:
            repo.update_escalation(
                escalation_id,
                {
                    "status": new_status,
                    "priority": new_priority,
                    "admin_notes": admin_notes,
                },
            )
            flash(f"Escalation {escalation_id} updated to {new_status}.", "success")
        return redirect(url_for("admin.escalations"))

    status_filter = (request.args.get("status") or "").strip()
    escalation_list = repo.list_escalations(
        status=status_filter if status_filter in ESCALATION_STATUSES else None
    )
    return render_template(
        "admin/escalations.html",
        escalations=escalation_list,
        statuses=ESCALATION_STATUSES,
        priorities=ESCALATION_PRIORITIES,
        status_filter=status_filter,
    )
