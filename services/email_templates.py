"""Branded HTML and plain-text email templates for TailorBooking notifications.

All dynamic values inserted into HTML templates are strictly escaped with
``html.escape`` to prevent HTML/XSS injection.

Transport note:
    Standard Amazon SNS ``email`` subscriptions deliver plain-text bodies.
    Both the readable plain-text body and the corresponding TailorBooking-branded
    HTML body are generated here so SNS sends clean text today and the exact
    same templates can deliver styled HTML if a direct HTML transport (such as
    Amazon SES) is enabled later.
"""

from __future__ import annotations

import html
from typing import Any


def build_order_detail_rows(
    order: dict[str, Any],
    *,
    include_price: bool = True,
    include_address: bool = True,
    include_customer_contact: bool = False,
) -> list[tuple[str, str]]:
    """Build role-scoped booking detail rows (only info relevant to recipient)."""
    rows: list[tuple[str, str]] = [
        ("Order ID", str(order.get("order_id", "N/A"))),
        ("Service Type", str(order.get("service_type", "Custom Tailoring"))),
        ("Category", str(order.get("service_category", "Stitching"))),
        (
            "Appointment Date",
            f"{order.get('appointment_date', 'TBD')} ({order.get('appointment_slot', 'Standard Slot')})",
        ),
        ("Pickup Date", str(order.get("pickup_date", "TBD"))),
        ("Delivery Date", str(order.get("delivery_date", "TBD"))),
        (
            "Fabric",
            f"{order.get('fabric_type', 'Customer Provided')} ({order.get('fabric_source', 'Customer own fabric')})",
        ),
    ]
    if include_address:
        rows.append(("Pickup Address", str(order.get("pickup_address", "On file"))))
    if include_customer_contact:
        rows.append(("Customer", str(order.get("customer_name", "Customer"))))
    if include_price:
        est = float(order.get("estimated_price", 0) or 0)
        rows.append(("Estimated Price", f"INR {est:,.2f}"))
    rows.append(("Status", str(order.get("status", "Pending"))))
    rows.append(("Progress", f"{int(order.get('progress_percent', 0) or 0)}%"))
    return rows


def render_email_text(
    *,
    greeting: str,
    intro: str,
    rows: list[tuple[str, str]] | None = None,
    notes: list[str] | None = None,
    closing: str = "Warm regards,\nThe TailorBooking Atelier Team",
) -> str:
    """Render a clean, readable plain-text email body (used by Amazon SNS email)."""
    parts = [greeting, "", intro]
    if rows:
        width = max(len(label) for label, _ in rows) + 1
        table_lines = [f"{(label + ':').ljust(width)} {value}" for label, value in rows]
        parts.extend(["", "\n".join(table_lines)])
    if notes:
        parts.extend(["", "\n".join(f"- {line}" for line in notes if line)])
    parts.extend(["", closing])
    return "\n".join(parts)


def render_email_html(
    *,
    heading: str,
    greeting: str,
    intro: str,
    rows: list[tuple[str, str]] | None = None,
    notes: list[str] | None = None,
    closing: str = "Warm regards,<br>The TailorBooking Atelier Team",
) -> str:
    """Render a TailorBooking-branded, XSS-safe HTML email body."""
    esc = html.escape
    rows_html = ""
    if rows:
        tr_items = []
        for label, value in rows:
            tr_items.append(
                "<tr>"
                f'<td style="padding:8px 12px;border-bottom:1px solid #e6dfd2;color:#6c665c;font-size:13px;white-space:nowrap;">{esc(label)}</td>'
                f'<td style="padding:8px 12px;border-bottom:1px solid #e6dfd2;color:#1a2234;font-size:13px;font-weight:600;">{esc(value)}</td>'
                "</tr>"
            )
        rows_html = (
            '<table role="presentation" cellpadding="0" cellspacing="0" width="100%" '
            'style="margin:18px 0;border-collapse:collapse;border:1px solid #e6dfd2;background:#ffffff;">'
            + "".join(tr_items)
            + "</table>"
        )

    notes_html = ""
    clean_notes = [n for n in (notes or []) if n]
    if clean_notes:
        li = "".join(
            f'<li style="margin:4px 0;color:#2f343f;font-size:13px;">{esc(item)}</li>'
            for item in clean_notes
        )
        notes_html = f'<ul style="margin:12px 0;padding-left:20px;">{li}</ul>'

    closing_html = (
        closing
        if closing == "Warm regards,<br>The TailorBooking Atelier Team"
        else esc(closing).replace("\n", "<br>")
    )

    return (
        "<!DOCTYPE html>"
        '<html lang="en"><head><meta charset="UTF-8">'
        f"<title>{esc(heading)}</title></head>"
        '<body style="margin:0;padding:24px;background:#faf8f4;font-family:Arial,Helvetica,sans-serif;color:#1a2234;">'
        '<table role="presentation" cellpadding="0" cellspacing="0" width="100%" '
        'style="max-width:600px;margin:0 auto;background:#ffffff;border:1px solid #e0d8ca;">'
        '<tr><td style="padding:20px 28px;background:#1a2234;border-bottom:3px solid #b08a4f;">'
        '<span style="font-family:Georgia,serif;font-size:22px;color:#faf8f4;letter-spacing:0.02em;">'
        'Tailor<span style="color:#d2b179;">Booking</span></span>'
        "</td></tr>"
        '<tr><td style="padding:28px;">'
        f'<h1 style="margin:0 0 14px;font-family:Georgia,serif;font-size:22px;color:#1a2234;font-weight:600;">{esc(heading)}</h1>'
        f'<p style="margin:0 0 12px;font-size:14px;line-height:1.5;color:#1a2234;">{esc(greeting)}</p>'
        f'<p style="margin:0 0 12px;font-size:14px;line-height:1.55;color:#3d414d;">{esc(intro)}</p>'
        f"{rows_html}"
        f"{notes_html}"
        f'<p style="margin:20px 0 0;font-size:13px;line-height:1.5;color:#5f5a51;">{closing_html}</p>'
        "</td></tr>"
        '<tr><td style="padding:14px 28px;background:#f4efe6;border-top:1px solid #e6dfd2;font-size:11px;color:#6c665c;">'
        "TailorBooking &middot; Custom Stitching, Alterations &amp; Appointments"
        "</td></tr>"
        "</table></body></html>"
    )
