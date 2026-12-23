"""Application-wide domain constants, workflow stages, and service catalog."""

from __future__ import annotations

# Roles
ROLE_CUSTOMER = "customer"
ROLE_TAILOR = "tailor"
ROLE_ADMIN = "admin"
ALL_ROLES = (ROLE_CUSTOMER, ROLE_TAILOR, ROLE_ADMIN)

# Tailor approval statuses
APPROVAL_PENDING = "pending"
APPROVAL_APPROVED = "approved"
APPROVAL_REJECTED = "rejected"
APPROVAL_STATUSES = (APPROVAL_PENDING, APPROVAL_APPROVED, APPROVAL_REJECTED)

# Order statuses
ORDER_STATUSES = [
    "Pending",
    "Confirmed",
    "Assigned",
    "In Progress",
    "Ready for Fitting",
    "Ready for Delivery",
    "Completed",
    "Cancelled",
]

# Ordered visual tracking timeline stages
ORDER_STAGES = [
    "Pending",
    "Confirmed",
    "Assigned",
    "In Progress",
    "Ready for Fitting",
    "Ready for Delivery",
    "Completed",
]

# Granular stitching progress milestones updated by tailors
STITCHING_PROGRESS_STEPS = [
    {"label": "Order Received", "percent": 10},
    {"label": "Fabric Inspection & Preparation", "percent": 20},
    {"label": "Pattern Drafting & Cutting", "percent": 40},
    {"label": "Basting & First Stitch", "percent": 60},
    {"label": "Trial Fitting & Adjustments", "percent": 75},
    {"label": "Finishing & Pressing", "percent": 90},
    {"label": "Quality Check & Ready", "percent": 100},
]

# Escalation / complaint enums
ESCALATION_CATEGORIES = [
    "Fit & Alteration Issue",
    "Delayed Delivery",
    "Pickup Scheduling Issue",
    "Fabric / Quality Concern",
    "Pricing / Billing Query",
    "Service Experience",
    "Other",
]

ESCALATION_PRIORITIES = ["Low", "Medium", "High", "Critical"]

ESCALATION_STATUSES = ["Open", "In Review", "Escalated", "Resolved", "Closed"]

# Fabric choices shown during customer booking. Availability is confirmed by the atelier.
FABRIC_TYPES = [
    "Cotton",
    "Linen",
    "Silk",
    "Wool",
    "Denim",
    "Velvet",
    "Satin",
    "Chiffon",
    "Georgette",
    "Other / Discuss at fitting",
]

FABRIC_SOURCES = ["Customer Provided", "Atelier Collection"]

# Service catalog with transparent pricing & typical turnaround days
SERVICE_CATALOG = [
    {
        "code": "bespoke_suit",
        "name": "Bespoke Two-Piece Suit",
        "category": "Stitching",
        "base_price": 4500,
        "duration_days": 10,
        "description": "Precision-drafted jacket and trousers with canvassed lapels and hand-finished buttonholes.",
        "icon": "bi-briefcase",
    },
    {
        "code": "shirt_stitching",
        "name": "Custom Dress Shirt",
        "category": "Stitching",
        "base_price": 950,
        "duration_days": 4,
        "description": "Tailored collar, cuff, and yoke fit with reinforced seams for crisp all-day comfort.",
        "icon": "bi-person-badge",
    },
    {
        "code": "trouser_stitching",
        "name": "Tailored Trousers",
        "category": "Stitching",
        "base_price": 1200,
        "duration_days": 5,
        "description": "Structured waistband, pleated or flat-front silhouette, and balanced drape.",
        "icon": "bi-scissors",
    },
    {
        "code": "ethnic_wear",
        "name": "Sherwani / Kurta / Lehenga",
        "category": "Stitching",
        "base_price": 3800,
        "duration_days": 12,
        "description": "Ceremonial and festive couture crafted with intricate detailing and flawless lining.",
        "icon": "bi-gem",
    },
    {
        "code": "dress_stitching",
        "name": "Evening Gown / Blouse / Dress",
        "category": "Stitching",
        "base_price": 2400,
        "duration_days": 7,
        "description": "Custom silhouettes with contoured darts, concealed closures, and luxury finishing.",
        "icon": "bi-stars",
    },
    {
        "code": "express_alteration",
        "name": "Precision Alteration",
        "category": "Alteration",
        "base_price": 450,
        "duration_days": 2,
        "description": "Hemming, tapering, waist adjustments, sleeve shortening, and zipper replacement.",
        "icon": "bi-rulers",
    },
    {
        "code": "bridal_alteration",
        "name": "Bridal & Couture Alteration",
        "category": "Alteration",
        "base_price": 1800,
        "duration_days": 5,
        "description": "Delicate resizing and bead-safe tailoring for bridal gowns, sarees, and formalwear.",
        "icon": "bi-heart",
    },
]

SERVICE_BY_NAME = {svc["name"]: svc for svc in SERVICE_CATALOG}
SERVICE_BY_CODE = {svc["code"]: svc for svc in SERVICE_CATALOG}

# Standard measurement profile fields (in inches)
MEASUREMENT_FIELDS = [
    {"key": "neck", "label": "Neck", "group": "Upper Body", "placeholder": "15.5"},
    {"key": "shoulder", "label": "Shoulder Width", "group": "Upper Body", "placeholder": "18.0"},
    {"key": "chest", "label": "Chest / Bust", "group": "Upper Body", "placeholder": "40.0"},
    {"key": "waist", "label": "Waist", "group": "Torso", "placeholder": "34.0"},
    {"key": "hip", "label": "Hip / Seat", "group": "Torso", "placeholder": "39.0"},
    {"key": "shirt_length", "label": "Top / Jacket Length", "group": "Upper Body", "placeholder": "29.5"},
    {"key": "sleeve_length", "label": "Sleeve Length", "group": "Upper Body", "placeholder": "25.0"},
    {"key": "bicep", "label": "Bicep", "group": "Upper Body", "placeholder": "14.0"},
    {"key": "wrist", "label": "Wrist / Cuff", "group": "Upper Body", "placeholder": "7.5"},
    {"key": "inseam", "label": "Inseam", "group": "Lower Body", "placeholder": "31.0"},
    {"key": "outseam", "label": "Outseam / Trouser Length", "group": "Lower Body", "placeholder": "41.5"},
    {"key": "thigh", "label": "Thigh", "group": "Lower Body", "placeholder": "23.5"},
    {"key": "ankle", "label": "Ankle / Hem Opening", "group": "Lower Body", "placeholder": "7.5"},
]

TAILOR_SPECIALTIES = [
    "Bespoke Suits",
    "Dress Shirts & Trousers",
    "Bridal & Evening Wear",
    "Ethnic & Ceremonial Couture",
    "Express Alterations",
    "Ladies Blouses & Kurtis",
]

TIME_SLOTS = [
    "09:00 AM - 11:00 AM",
    "11:00 AM - 01:00 PM",
    "02:00 PM - 04:00 PM",
    "04:00 PM - 06:00 PM",
    "06:00 PM - 08:00 PM",
]
