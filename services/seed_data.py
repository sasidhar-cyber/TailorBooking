"""Sample development data seeder for TailorBooking local mode.

Passwords are read from environment variables (SEED_ADMIN_PASSWORD,
SEED_TAILOR_PASSWORD, SEED_CUSTOMER_PASSWORD) — never hardcoded in source code.
If omitted in local development mode, ephemeral credentials are generated per
startup and logged to the console.
"""

from __future__ import annotations

import secrets
from datetime import date, timedelta
from typing import Any

from models.constants import APPROVAL_APPROVED, APPROVAL_PENDING
from models.entities import Customer, Escalation, Feedback, Order, Tailor, utc_now_iso
from services.auth_service import hash_password
from services.local_repository import LocalRepository


def _day_offset(days: int) -> str:
    return (date.today() + timedelta(days=days)).isoformat()


def seed_local_repository(repo: LocalRepository, config: dict[str, Any], logger: Any = None) -> None:
    """Populate realistic tailoring sample records for Phase 1 local demos."""
    admin_pw = config.get("SEED_ADMIN_PASSWORD") or secrets.token_urlsafe(10)
    tailor_pw = config.get("SEED_TAILOR_PASSWORD") or secrets.token_urlsafe(10)
    customer_pw = config.get("SEED_CUSTOMER_PASSWORD") or secrets.token_urlsafe(10)

    if logger and not config.get("SEED_ADMIN_PASSWORD"):
        logger.warning(
            "SEED_ADMIN_PASSWORD not set; generated ephemeral local admin password for %s.",
            config.get("ADMIN_EMAIL", "admin@tailorbooking.local"),
        )

    now = utc_now_iso()

    # Admin account
    repo.save_admin(
        {
            "admin_id": "ADM-001",
            "full_name": "Atelier Administrator",
            "email": config.get("ADMIN_EMAIL", "admin@tailorbooking.local"),
            "password_hash": hash_password(admin_pw),
            "role": "admin",
            "created_at": now,
        }
    )

    # Sample customers
    customer_1 = Customer(
        customer_id="CUST-1001",
        full_name="Aarav Mehta",
        email="aarav.mehta@example.com",
        password_hash=hash_password(customer_pw),
        phone="+91 98765 43210",
        address="14 Jubilee Enclave, Road No. 36",
        city="Hyderabad",
        postal_code="500033",
        measurements={
            "neck": "15.5",
            "shoulder": "18.2",
            "chest": "40.5",
            "waist": "34.0",
            "hip": "39.0",
            "shirt_length": "29.5",
            "sleeve_length": "25.0",
            "bicep": "14.2",
            "wrist": "7.5",
            "inseam": "31.0",
            "outseam": "41.5",
            "thigh": "23.5",
            "ankle": "7.5",
        },
        measurement_unit="inches",
        measurement_notes="Prefers tailored slim fit with comfortable shoulder room.",
        measurements_updated_at=_day_offset(-5),
        created_at=_day_offset(-30) + "T09:15:00+00:00",
        updated_at=_day_offset(-5) + "T12:00:00+00:00",
    )
    customer_2 = Customer(
        customer_id="CUST-1002",
        full_name="Priya Nair",
        email="priya.nair@example.com",
        password_hash=hash_password(customer_pw),
        phone="+91 98220 11223",
        address="22 Indiranagar 100 Feet Road",
        city="Bengaluru",
        postal_code="560038",
        measurements={
            "neck": "13.5",
            "shoulder": "15.0",
            "chest": "35.5",
            "waist": "29.0",
            "hip": "37.5",
            "shirt_length": "25.0",
            "sleeve_length": "22.5",
            "inseam": "29.5",
            "outseam": "39.5",
        },
        measurement_unit="inches",
        measurement_notes="Concealed side zip preferred on ethnic blouses.",
        measurements_updated_at=_day_offset(-9),
        created_at=_day_offset(-25) + "T11:20:00+00:00",
        updated_at=_day_offset(-9) + "T10:30:00+00:00",
    )
    repo.save_customer(customer_1.to_dict())
    repo.save_customer(customer_2.to_dict())

    # Sample tailors (2 approved, 1 pending approval)
    tailor_1 = Tailor(
        tailor_id="TLR-2001",
        full_name="Vikram Kulkarni",
        email="vikram.tailor@example.com",
        password_hash=hash_password(tailor_pw),
        phone="+91 90001 55443",
        specialty="Bespoke Suits",
        experience_years=14,
        shop_address="Studio 4, Banjara Hills Atelier",
        bio="Master Savile-trained cutter specializing in structured navy suits and tuxedos.",
        approval_status=APPROVAL_APPROVED,
        availability_status="Available",
        rating=4.9,
        completed_orders=128,
        created_at=_day_offset(-60) + "T08:00:00+00:00",
    )
    tailor_2 = Tailor(
        tailor_id="TLR-2002",
        full_name="Meera Deshmukh",
        email="meera.tailor@example.com",
        password_hash=hash_password(tailor_pw),
        phone="+91 90002 66778",
        specialty="Bridal & Evening Wear",
        experience_years=11,
        shop_address="Atelier 9, Koregaon Park",
        bio="Couture specialist in evening gowns, bridal blouses, and delicate embroidery alterations.",
        approval_status=APPROVAL_APPROVED,
        availability_status="Available",
        rating=4.8,
        completed_orders=96,
        created_at=_day_offset(-45) + "T08:30:00+00:00",
    )
    tailor_3 = Tailor(
        tailor_id="TLR-2003",
        full_name="Rohan Verma",
        email="rohan.tailor@example.com",
        password_hash=hash_password(tailor_pw),
        phone="+91 90003 77889",
        specialty="Express Alterations",
        experience_years=6,
        shop_address="Workshop 2, Madhapur",
        bio="Fast-turnaround specialist in denim hemming, shirt tapering, and zipper repairs.",
        approval_status=APPROVAL_PENDING,
        availability_status="Unavailable",
        rating=0.0,
        completed_orders=0,
        created_at=_day_offset(-2) + "T14:15:00+00:00",
    )
    repo.save_tailor(tailor_1.to_dict())
    repo.save_tailor(tailor_2.to_dict())
    repo.save_tailor(tailor_3.to_dict())

    # Sample orders across lifecycle
    orders = [
        Order(
            order_id="TB-2026-1001",
            customer_id=customer_1.customer_id,
            customer_name=customer_1.full_name,
            customer_email=customer_1.email,
            service_type="Bespoke Two-Piece Suit",
            service_category="Stitching",
            garment_description="Midnight navy wool peak-lapel suit with satin inner lining.",
            fabric_type="Italian Merino Wool",
            appointment_date=_day_offset(-6),
            appointment_slot="11:00 AM - 01:00 PM",
            pickup_date=_day_offset(-5),
            delivery_date=_day_offset(4),
            pickup_address=f"{customer_1.address}, {customer_1.city} - {customer_1.postal_code}",
            estimated_price=4500.0,
            status="In Progress",
            progress_percent=60,
            progress_note="Basting and first stitch completed. Ready for mid-week check.",
            tailor_id=tailor_1.tailor_id,
            tailor_name=tailor_1.full_name,
            measurement_snapshot=customer_1.measurements,
            special_instructions="Gold-tone horn buttons on cuffs, ticket pocket requested.",
            status_history=[
                {
                    "status": "Pending",
                    "note": "Order placed by customer.",
                    "updated_by": customer_1.full_name,
                    "timestamp": _day_offset(-8) + "T10:15:00+00:00",
                },
                {
                    "status": "Assigned",
                    "note": f"Assigned to {tailor_1.full_name}.",
                    "updated_by": "Atelier Administrator",
                    "timestamp": _day_offset(-7) + "T13:00:00+00:00",
                },
                {
                    "status": "In Progress",
                    "note": "Pattern drafted and basting completed.",
                    "updated_by": tailor_1.full_name,
                    "timestamp": _day_offset(-2) + "T16:45:00+00:00",
                },
            ],
            created_at=_day_offset(-8) + "T10:15:00+00:00",
            updated_at=_day_offset(-2) + "T16:45:00+00:00",
        ),
        Order(
            order_id="TB-2026-1002",
            customer_id=customer_1.customer_id,
            customer_name=customer_1.full_name,
            customer_email=customer_1.email,
            service_type="Custom Dress Shirt",
            service_category="Stitching",
            garment_description="Crisp white Egyptian cotton spread-collar dress shirt.",
            fabric_type="Egyptian Cotton",
            appointment_date=_day_offset(-18),
            appointment_slot="02:00 PM - 04:00 PM",
            pickup_date=_day_offset(-17),
            delivery_date=_day_offset(-12),
            pickup_address=f"{customer_1.address}, {customer_1.city} - {customer_1.postal_code}",
            estimated_price=950.0,
            status="Completed",
            progress_percent=100,
            progress_note="Delivered and signed off by customer.",
            tailor_id=tailor_1.tailor_id,
            tailor_name=tailor_1.full_name,
            measurement_snapshot=customer_1.measurements,
            special_instructions="Monogram 'AM' on left cuff in subtle silver thread.",
            status_history=[
                {
                    "status": "Pending",
                    "note": "Order placed by customer.",
                    "updated_by": customer_1.full_name,
                    "timestamp": _day_offset(-20) + "T09:00:00+00:00",
                },
                {
                    "status": "Completed",
                    "note": "Quality checked and delivered.",
                    "updated_by": tailor_1.full_name,
                    "timestamp": _day_offset(-12) + "T17:30:00+00:00",
                },
            ],
            created_at=_day_offset(-20) + "T09:00:00+00:00",
            updated_at=_day_offset(-12) + "T17:30:00+00:00",
        ),
        Order(
            order_id="TB-2026-1003",
            customer_id=customer_2.customer_id,
            customer_name=customer_2.full_name,
            customer_email=customer_2.email,
            service_type="Evening Gown / Blouse / Dress",
            service_category="Stitching",
            garment_description="Champagne silk pleated evening dress with concealed zipper.",
            fabric_type="Raw Mulberry Silk",
            appointment_date=_day_offset(1),
            appointment_slot="04:00 PM - 06:00 PM",
            pickup_date=_day_offset(2),
            delivery_date=_day_offset(9),
            pickup_address=f"{customer_2.address}, {customer_2.city} - {customer_2.postal_code}",
            estimated_price=2400.0,
            status="Assigned",
            progress_percent=20,
            progress_note="Fabric inspection scheduled upon pickup.",
            tailor_id=tailor_2.tailor_id,
            tailor_name=tailor_2.full_name,
            measurement_snapshot=customer_2.measurements,
            special_instructions="Keep hemline 1 inch longer for evening heels.",
            status_history=[
                {
                    "status": "Pending",
                    "note": "Order placed by customer.",
                    "updated_by": customer_2.full_name,
                    "timestamp": _day_offset(-3) + "T12:10:00+00:00",
                },
                {
                    "status": "Assigned",
                    "note": f"Assigned to {tailor_2.full_name}.",
                    "updated_by": "Atelier Administrator",
                    "timestamp": _day_offset(-2) + "T09:20:00+00:00",
                },
            ],
            created_at=_day_offset(-3) + "T12:10:00+00:00",
            updated_at=_day_offset(-2) + "T09:20:00+00:00",
        ),
        Order(
            order_id="TB-2026-1004",
            customer_id=customer_2.customer_id,
            customer_name=customer_2.full_name,
            customer_email=customer_2.email,
            service_type="Precision Alteration",
            service_category="Alteration",
            garment_description="Taper waist and shorten sleeves on two formal blazers.",
            fabric_type="Customer Provided",
            appointment_date=_day_offset(2),
            appointment_slot="09:00 AM - 11:00 AM",
            pickup_date=_day_offset(2),
            delivery_date=_day_offset(5),
            pickup_address=f"{customer_2.address}, {customer_2.city} - {customer_2.postal_code}",
            estimated_price=450.0,
            status="Pending",
            progress_percent=10,
            progress_note="Awaiting administrator review and tailor assignment.",
            tailor_id="",
            tailor_name="",
            measurement_snapshot=customer_2.measurements,
            special_instructions="Preserve original blazer cuff buttons.",
            status_history=[
                {
                    "status": "Pending",
                    "note": "Order placed by customer.",
                    "updated_by": customer_2.full_name,
                    "timestamp": _day_offset(-1) + "T15:00:00+00:00",
                }
            ],
            created_at=_day_offset(-1) + "T15:00:00+00:00",
            updated_at=_day_offset(-1) + "T15:00:00+00:00",
        ),
    ]
    for order in orders:
        repo.save_order(order.to_dict())

    # Sample feedback
    fb_1 = Feedback(
        feedback_id="FDB-3001",
        order_id="TB-2026-1002",
        customer_id=customer_1.customer_id,
        customer_name=customer_1.full_name,
        tailor_id=tailor_1.tailor_id,
        tailor_name=tailor_1.full_name,
        rating=5,
        comments="Exceptional collar roll and immaculate monogramming. Delivered right on schedule.",
        admin_response="Thank you, Aarav! We are thrilled with your review and look forward to your suit fitting.",
        created_at=_day_offset(-10) + "T18:20:00+00:00",
    )
    repo.save_feedback(fb_1.to_dict())

    # Sample escalation
    esc_1 = Escalation(
        escalation_id="ESC-4001",
        order_id="TB-2026-1001",
        customer_id=customer_1.customer_id,
        customer_name=customer_1.full_name,
        category="Pickup Scheduling Issue",
        priority="Medium",
        subject="Confirm afternoon trial fitting slot",
        description="Would like to move the trial fitting from morning to 04:00 PM if available.",
        status="In Review",
        admin_notes="Checking tailor availability for the 04:00 PM - 06:00 PM window.",
        created_at=_day_offset(-1) + "T11:45:00+00:00",
        updated_at=_day_offset(-1) + "T14:00:00+00:00",
    )
    repo.save_escalation(esc_1.to_dict())
