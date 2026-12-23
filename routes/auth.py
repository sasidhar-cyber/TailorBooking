"""Authentication blueprint: login, customer & tailor registration, logout."""

from __future__ import annotations

import uuid

from flask import Blueprint, flash, redirect, render_template, request, url_for

from models.constants import (
    APPROVAL_APPROVED,
    APPROVAL_PENDING,
    APPROVAL_REJECTED,
    ROLE_ADMIN,
    ROLE_CUSTOMER,
    ROLE_TAILOR,
    TAILOR_SPECIALTIES,
)
from models.entities import Customer, Tailor
from services.auth_service import (
    current_user,
    dashboard_url_for_role,
    hash_password,
    is_safe_url,
    is_valid_email,
    is_valid_phone,
    login_user_session,
    logout_user_session,
    sanitize_text,
    validate_password_strength,
    verify_password,
)
from services.data_service import get_repo
from services.notification_service import get_notification_service

auth_bp = Blueprint("auth", __name__, url_prefix="/auth")


@auth_bp.route("/login", methods=["GET", "POST"])
def login() -> object:
    active = current_user()
    if active:
        return redirect(dashboard_url_for_role(active["role"]))

    if request.method == "POST":
        email = (request.form.get("email") or "").strip().lower()
        password = request.form.get("password") or ""
        role = (request.form.get("role") or ROLE_CUSTOMER).strip().lower()
        next_url = request.args.get("next") or request.form.get("next")

        if not is_valid_email(email) or not password:
            flash("Please enter a valid email address and password.", "danger")
            return render_template("auth/login.html", selected_role=role, email=email), 400

        repo = get_repo()

        if role == ROLE_ADMIN:
            admin = repo.get_admin_by_email(email)
            if not admin or not verify_password(admin.get("password_hash", ""), password):
                flash("Invalid administrator credentials.", "danger")
                return render_template("auth/login.html", selected_role=role, email=email), 401
            login_user_session(
                user_id=admin.get("admin_id") or admin.get("customer_id", "ADM-001"),
                role=ROLE_ADMIN,
                full_name=admin.get("full_name", "Administrator"),
                email=admin["email"],
            )
            flash("Signed in to the Administrator Console.", "success")

        elif role == ROLE_TAILOR:
            tailor = repo.get_tailor_by_email(email)
            if not tailor or not verify_password(tailor.get("password_hash", ""), password):
                flash("Invalid tailor email or password.", "danger")
                return render_template("auth/login.html", selected_role=role, email=email), 401
            if tailor.get("approval_status") == APPROVAL_PENDING:
                flash(
                    "Your tailor account is pending administrator approval. "
                    "You will be able to sign in once approved.",
                    "warning",
                )
                return render_template("auth/login.html", selected_role=role, email=email), 403
            if tailor.get("approval_status") == APPROVAL_REJECTED:
                flash(
                    "Your tailor application was rejected. Please contact the administrator.",
                    "danger",
                )
                return render_template("auth/login.html", selected_role=role, email=email), 403
            login_user_session(
                user_id=tailor["tailor_id"],
                role=ROLE_TAILOR,
                full_name=tailor["full_name"],
                email=tailor["email"],
            )
            flash(f"Welcome back, {tailor['full_name']}.", "success")

        else:
            customer = repo.get_customer_by_email(email)
            if (
                not customer
                or customer.get("role") == ROLE_ADMIN
                or not verify_password(customer.get("password_hash", ""), password)
            ):
                flash("Invalid customer email or password.", "danger")
                return render_template("auth/login.html", selected_role=role, email=email), 401
            login_user_session(
                user_id=customer["customer_id"],
                role=ROLE_CUSTOMER,
                full_name=customer["full_name"],
                email=customer["email"],
            )
            flash(f"Welcome back, {customer['full_name']}!", "success")

        if next_url and is_safe_url(next_url):
            return redirect(next_url)
        return redirect(dashboard_url_for_role(role))

    requested_role = (request.args.get("role") or ROLE_CUSTOMER).strip().lower()
    if requested_role not in {ROLE_CUSTOMER, ROLE_TAILOR, ROLE_ADMIN}:
        requested_role = ROLE_CUSTOMER
    return render_template("auth/login.html", selected_role=requested_role)


@auth_bp.route("/register", methods=["GET", "POST"])
def register() -> object:
    active = current_user()
    if active:
        return redirect(dashboard_url_for_role(active["role"]))

    if request.method == "POST":
        full_name = sanitize_text(request.form.get("full_name"), 100)
        email = (request.form.get("email") or "").strip().lower()
        phone = sanitize_text(request.form.get("phone"), 25)
        address = sanitize_text(request.form.get("address"), 200)
        city = sanitize_text(request.form.get("city"), 60)
        postal_code = sanitize_text(request.form.get("postal_code"), 20)
        password = request.form.get("password") or ""
        confirm_password = request.form.get("confirm_password") or ""

        form_data = {
            "full_name": full_name,
            "email": email,
            "phone": phone,
            "address": address,
            "city": city,
            "postal_code": postal_code,
        }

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

        repo = get_repo()
        if not errors and (repo.get_customer_by_email(email) or repo.get_admin_by_email(email)):
            errors.append("An account with this email already exists.")

        if errors:
            for err in errors:
                flash(err, "danger")
            return render_template("auth/register.html", form_data=form_data), 400

        customer_id = f"CUST-{uuid.uuid4().hex[:8].upper()}"
        customer = Customer(
            customer_id=customer_id,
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
        flash("Account created successfully! Start by saving your measurements or booking a service.", "success")
        return redirect(url_for("customer.dashboard"))

    return render_template("auth/register.html", form_data={})


@auth_bp.route("/register/tailor", methods=["GET", "POST"])
def register_tailor() -> object:
    active = current_user()
    if active:
        return redirect(dashboard_url_for_role(active["role"]))

    if request.method == "POST":
        full_name = sanitize_text(request.form.get("full_name"), 100)
        email = (request.form.get("email") or "").strip().lower()
        phone = sanitize_text(request.form.get("phone"), 25)
        specialty = sanitize_text(request.form.get("specialty"), 80)
        experience_raw = (request.form.get("experience_years") or "0").strip()
        shop_address = sanitize_text(request.form.get("shop_address"), 200)
        bio = sanitize_text(request.form.get("bio"), 400)
        password = request.form.get("password") or ""
        confirm_password = request.form.get("confirm_password") or ""

        form_data = {
            "full_name": full_name,
            "email": email,
            "phone": phone,
            "specialty": specialty,
            "experience_years": experience_raw,
            "shop_address": shop_address,
            "bio": bio,
        }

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
            experience_years = max(0, min(60, int(experience_raw)))
        except ValueError:
            experience_years = 0
            errors.append("Years of experience must be a valid number.")
        pw_error = validate_password_strength(password)
        if pw_error:
            errors.append(pw_error)
        if password != confirm_password:
            errors.append("Passwords do not match.")

        repo = get_repo()
        if not errors and repo.get_tailor_by_email(email):
            errors.append("A tailor application with this email already exists.")

        if errors:
            for err in errors:
                flash(err, "danger")
            return (
                render_template(
                    "auth/register_tailor.html",
                    specialties=TAILOR_SPECIALTIES,
                    form_data=form_data,
                ),
                400,
            )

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
        flash(
            "Tailor application submitted! An administrator will review and approve your profile shortly.",
            "info",
        )
        return redirect(url_for("auth.login", role=ROLE_TAILOR))

    return render_template(
        "auth/register_tailor.html",
        specialties=TAILOR_SPECIALTIES,
        form_data={},
    )


@auth_bp.route("/logout", methods=["POST"])
def logout() -> object:
    logout_user_session()
    flash("You have been signed out securely.", "info")
    return redirect(url_for("main.index"))
